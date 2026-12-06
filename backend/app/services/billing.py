"""会员、套餐限额、兑换码（2026-12-05）。

现在只有两档：免费（阅读器）和「创作者」（CreateHub + 发布 + 更多订阅与 AI 次数）。管理员不受限。
会员只靠 ``extend()`` 变化——兑换码、管理员赠送、以后的在线支付回调都走它；``ref`` 唯一，
同一笔（同一个兑换码、同一个支付单号）调多少次只算一次。
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import BillingEvent, FeedKind, FeedSubscription, Membership, RedeemCode, UsageCounter, User
from . import runtime_settings

PLANS = ("creator",)
CREATOR_REQUIRED = "需要创作者会员"

# 免费用户能加的来源：公开接口、不占服务器登录号的。
FREE_KINDS = frozenset({
    FeedKind.rss, FeedKind.website, FeedKind.github_trending, FeedKind.hackernews, FeedKind.reddit,
    FeedKind.v2ex, FeedKind.design, FeedKind.douyin_hot, FeedKind.xhs_hot_60s,
})
# 创作者再加上要用服务器上的采集号（X、小红书、国内平台）去搜的。
CREATOR_KINDS = FREE_KINDS | {FeedKind.twitter, FeedKind.x_search, FeedKind.social_search, FeedKind.xhs_search, FeedKind.epwk}
# push / telegram 这类要服务器另配凭据的，只给管理员。

KIND_LABELS = {
    "summary": "摘要", "translate": "翻译", "ai_page": "AI 页面",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _user(db: Session, user: User | int | None) -> User | None:
    if user is None or isinstance(user, User):
        return user
    return db.get(User, user)


def membership(db: Session, user_id: int) -> Membership | None:
    return db.get(Membership, user_id)


def active_until(db: Session, user_id: int) -> datetime | None:
    m = membership(db, user_id)
    exp = _aware(m.expires_at) if m else None
    return exp if exp and exp > _now() else None


def is_creator(db: Session, user: User | int | None) -> bool:
    """管理员，或者创作者会员没过期。"""
    u = _user(db, user)
    if u is None:
        return False
    return u.role == "admin" or active_until(db, u.id) is not None


def plan_of(db: Session, user: User | int | None) -> str:
    u = _user(db, user)
    if u is None:
        return "free"
    if u.role == "admin":
        return "admin"
    return "creator" if active_until(db, u.id) else "free"


def limits(db: Session, user: User | int | None) -> dict:
    plan = plan_of(db, user)
    conf = runtime_settings.load(db)
    if plan == "admin":
        return {"max_feeds": None, "ai_daily": None, "kinds": None}
    prefix = "plan_creator_" if plan == "creator" else "plan_free_"
    kinds = CREATOR_KINDS if plan == "creator" else FREE_KINDS
    return {
        "max_feeds": int(conf.get(prefix + "max_feeds") or 0),
        "ai_daily": int(conf.get(prefix + "ai_daily") or 0),
        "kinds": sorted(k.value for k in kinds),
    }


def usage_today(db: Session, user_id: int) -> dict[str, int]:
    rows = db.execute(select(UsageCounter.kind, UsageCounter.count).where(
        UsageCounter.user_id == user_id, UsageCounter.day == date.today())).all()
    out = {k: 0 for k in KIND_LABELS}
    out.update({k: int(c) for k, c in rows})
    out["total"] = sum(v for k, v in out.items() if k in KIND_LABELS)
    return out


def entitlements(db: Session, user: User | int) -> dict:
    u = _user(db, user)
    if u is None:
        return {"plan": "free", "creator": False, "expires_at": None, "limits": {}, "usage": {}, "feeds": 0}
    exp = active_until(db, u.id)
    feeds = int(db.scalar(select(func.count(FeedSubscription.id)).where(FeedSubscription.user_id == u.id)) or 0)
    return {
        "plan": plan_of(db, u),
        "creator": is_creator(db, u),
        "expires_at": exp.isoformat() if exp else None,
        "limits": limits(db, u),
        "usage": usage_today(db, u.id),
        "feeds": feeds,
    }


# ------------------------------------------------------------------ checks
def require_creator(db: Session, user: User | int | None) -> None:
    if not is_creator(db, user):
        raise HTTPException(402, CREATOR_REQUIRED)


def check_can_add_feed(db: Session, user: User | int, kind: FeedKind) -> None:
    """加订阅前：来源类型和数量是否在套餐里。管理员不查。"""
    u = _user(db, user)
    if u is None or u.role == "admin":
        return
    lim = limits(db, u)
    if kind not in CREATOR_KINDS:
        raise HTTPException(403, "这种来源只有管理员能添加")
    if kind.value not in lim["kinds"]:
        raise HTTPException(402, f"{CREATOR_REQUIRED}才能添加这种来源")
    have = int(db.scalar(select(func.count(FeedSubscription.id)).where(FeedSubscription.user_id == u.id)) or 0)
    if lim["max_feeds"] is not None and have >= lim["max_feeds"]:
        hint = "，升级创作者可订更多" if plan_of(db, u) == "free" else ""
        raise HTTPException(422, f"订阅数已到上限 {lim['max_feeds']} 个{hint}")


def consume_ai(db: Session, user: User | int | None, kind: str) -> None:
    """阅读器里手动 AI 一次：超过今天的次数 429，否则记一次（随调用方的事务提交）。管理员不限。"""
    u = _user(db, user)
    if u is None or u.role == "admin":
        return
    from . import ai_jobs
    if ai_jobs.own_agent_kind(db, u.id):
        return  # 用自己的外部 Agent，不花站点额度
    cap = limits(db, u)["ai_daily"] or 0
    today = date.today()
    row = db.get(UsageCounter, (u.id, today, kind))
    used = int(db.scalar(select(func.coalesce(func.sum(UsageCounter.count), 0)).where(
        UsageCounter.user_id == u.id, UsageCounter.day == today)) or 0)
    if used >= cap:
        hint = "，升级创作者可用更多" if plan_of(db, u) == "free" else ""
        raise HTTPException(429, f"今天的 AI 次数（{cap} 次）用完了{hint}")
    if row is None:
        db.add(UsageCounter(user_id=u.id, day=today, kind=kind, count=1))
    else:
        row.count += 1
    db.flush()


# ------------------------------------------------------------------ membership changes
def extend(
    db: Session, user_id: int, *, days: int, kind: str, ref: str, plan: str = "creator", note: str = "",
) -> Membership | None:
    """给会员加（days>0）或减（days<0）天数。同一个 ref 只生效一次：重复调用直接返回现状。

    加：从「现在」和「原到期时间」里较晚的那个往后加。减到现在之前 = 立即过期。不 commit。
    """
    if plan not in PLANS:
        raise ValueError(f"unknown plan {plan}")
    if db.scalar(select(BillingEvent.id).where(BillingEvent.ref == ref)) is not None:
        return membership(db, user_id)
    now = _now()
    m = membership(db, user_id)
    base = max(now, _aware(m.expires_at)) if m and m.expires_at else now
    if days < 0:
        base = _aware(m.expires_at) if m and m.expires_at else now
    expires = base + timedelta(days=days)
    if m is None:
        m = Membership(user_id=user_id, plan=plan, expires_at=expires)
        db.add(m)
    else:
        m.plan = plan
        m.expires_at = expires
    event = BillingEvent(user_id=user_id, kind=kind, plan=plan, days=days, ref=ref[:120], note=note[:300],
                         expires_after=expires)
    try:
        with db.begin_nested():
            db.add(event)
            db.flush()
    except IntegrityError:  # 并发下另一个请求先记了同一个 ref
        db.refresh(m)
        return m
    return m


def _hash(code: str) -> str:
    return hashlib.sha256(normalize(code).encode()).hexdigest()


def normalize(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 去掉了 0/O/1/I，手抄不出错


def generate_codes(db: Session, *, count: int, days: int, batch: str = "", note: str = "", plan: str = "creator") -> list[str]:
    """批量生成兑换码，返回明文（只这一次）。格式 XXXX-XXXX-XXXX-XXXX。不 commit。"""
    out = []
    while len(out) < count:
        raw = "".join(secrets.choice(_ALPHABET) for _ in range(16))
        pretty = "-".join(raw[i:i + 4] for i in range(0, 16, 4))
        h = _hash(raw)
        if db.scalar(select(RedeemCode.id).where(RedeemCode.code_hash == h)) is not None:
            continue
        db.add(RedeemCode(code_hash=h, hint=raw[-4:], plan=plan, days=days, batch=batch[:60], note=note[:200]))
        out.append(pretty)
    db.flush()
    return out


def find_code(db: Session, code: str) -> RedeemCode | None:
    norm = normalize(code)
    if len(norm) != 16:
        return None
    return db.scalar(select(RedeemCode).where(RedeemCode.code_hash == _hash(norm)))


def redeem(db: Session, user_id: int, code: str) -> Membership:
    """用掉一个兑换码。码不存在 / 已用过 → 400。不 commit。"""
    row = find_code(db, code)
    if row is None:
        raise HTTPException(400, "兑换码不对")
    if row.used_by is not None:
        if row.used_by == user_id:
            raise HTTPException(409, "这个兑换码你已经用过了")
        raise HTTPException(409, "这个兑换码已经被用过了")
    # 条件更新抢占：两个人同时兑同一个码，只有一个能把 used_by 从空改成自己。
    claimed = db.execute(
        update(RedeemCode).where(RedeemCode.id == row.id, RedeemCode.used_by.is_(None))
        .values(used_by=user_id, used_at=_now())
    ).rowcount
    if not claimed:
        raise HTTPException(409, "这个兑换码已经被用过了")
    m = extend(db, user_id, days=row.days, kind="redeem", ref=f"code:{row.id}", plan=row.plan,
               note=f"兑换码 …{row.hint}")
    assert m is not None
    return m
