"""自媒体账号（2026-10-05）：每个平台可以有好几个号，出片后按规则或让 AI 挑发到哪个号。

2026-10-10 起登录态加密存在这一行的 session_enc 里（services/vault.py），扫码登录、检查登录、发布
都由 browser 容器（app/modules/browser、app/modules/publish）去跑，不再经过 social-auto-upload。
每个号属于一个用户（owner_id）：成员的内容只发成员自己的号，管理员的内容发管理员的号（owner_id 为空的
老号算管理员的）——这条规则只在 owner_accounts() 里写一次，接口和发布队列都用它。

**一条视频在一个平台上只发一个号**：发布结果按平台记（create_tasks.publish_results[平台]）。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import SocialAccount, User
from . import llm

logger = logging.getLogger(__name__)

# 分发器（tuoken tools/dispatcher.mjs）能发的就这四个；sau 还认视频号、微博等，但上传参数不一样，没接。
PLATFORMS: dict[str, str] = {
    "douyin": "抖音",
    "xiaohongshu": "小红书",
    "kuaishou": "快手",
    "bilibili": "B 站",
}
# 图文平台（2026-10-09）：发文章，不是发视频。账号管理页和视频的放在一起，但视频管线、稿件台「通过」
# 弹窗只认上面的 PLATFORMS；文章走 api/articles.py。登录态同样在 sau 的 cookies/ 里。
ARTICLE_PLATFORMS: dict[str, str] = {
    "zhihu": "知乎",
    "csdn": "CSDN",
}
# 采集号（2026-12-03）：只拿来抓内容，不发布。X 登录好后 auth_token 自动写进 x_search_auth_token，
# 推特账号和 X 搜索都用它（modules/browser/login.py 的 _finish）。设置里「信息渠道 → 社交媒体」管它。
COLLECT_PLATFORMS: dict[str, str] = {
    "x": "X（推特）",
}
# 仅登录（2026-12-05）：能扫码登录、能定时检查，还没有上传自动化。发布队列、稿件台都不认它们。
LOGIN_ONLY_PLATFORMS: dict[str, str] = {
    "weibo": "微博",
    "channels": "视频号",
}
PUBLISH_PLATFORMS: dict[str, str] = {**PLATFORMS, **ARTICLE_PLATFORMS, **LOGIN_ONLY_PLATFORMS}
ALL_PLATFORMS: dict[str, str] = {**PUBLISH_PLATFORMS, **COLLECT_PLATFORMS}
# 采集号能建在哪些平台：X，加上需求雷达 / 国内平台搜索要在网页版搜的几个。
SEARCH_PLATFORMS: dict[str, str] = {"douyin": "抖音", "xiaohongshu": "小红书", "kuaishou": "快手"}
PURPOSES = ("publish", "collect")
STATUSES = ("connected", "expired", "unknown", "never")


def is_collect_account(a: SocialAccount) -> bool:
    """采集用的号（purpose=collect）：X 采集号、各平台的搜索号。从不拿来发布。

    purpose 列加上之前的对象（或者还没落库的）按老规则认：X，或者标识 radar。"""
    purpose = getattr(a, "purpose", None)
    if purpose in PURPOSES:
        return purpose == "collect"
    return a.platform in COLLECT_PLATFORMS or a.key == SEARCH_KEY


def infer_purpose(platform: str, key: str, asked: str | None = None) -> str:
    """建号时的用途：明说了就按说的；X 和标识 radar 的一定是采集号。"""
    if platform in COLLECT_PLATFORMS or key == SEARCH_KEY:
        return "collect"
    return asked if asked in PURPOSES else "publish"


def platform_media(pid: str) -> str:
    if pid in PLATFORMS:
        return "video"
    if pid in ARTICLE_PLATFORMS:
        return "article"
    return "login" if pid in LOGIN_ONLY_PLATFORMS else "collect"


def owner_is_admin(db: Session, a: SocialAccount) -> bool:
    if a.owner_id is None:
        return True
    u = db.get(User, a.owner_id)
    return u is not None and u.role == "admin"


def writes_global_credentials(db: Session, a: SocialAccount) -> bool:
    """这个号登录好了能不能写全站的采集凭据（x_search_auth_token）：只有管理员的 X 采集号能。

    2026-12-05 的安全修复：以前任何人登录 X 都会覆盖全站令牌。"""
    return a.platform == "x" and is_collect_account(a) and owner_is_admin(db, a)


def login_basename(account_id: int, platform: str, key: str) -> str:
    """远程登录的画面、状态文件名。带上 id：标识只在同一个人里唯一，两个人都能有 douyin/main。"""
    return f"{platform}_{key}_{account_id}"


def status_of(good: bool | None, has_session: bool) -> str:
    if not has_session:
        return "never"
    return "connected" if good else "expired" if good is False else "unknown"


def record_check(a: SocialAccount, good: bool | None, detail: str, *, when: datetime | None = None) -> None:
    """一次检查（登录完、定时检查、手动检查、导入 Cookie、采集碰壁）的结果写回这一行。调用方提交。"""
    now = when or datetime.now(timezone.utc)
    if good is None and a.session_enc and a.status in ("connected", "expired"):
        # 这次没查出来（网络抖了、页面改版）：别把「已连接 / 已过期」冲成「未知」，记下原因就好。
        a.checked_at = a.last_checked_at = now
        a.detail = a.last_error = (detail or "")[:2000]
        return
    a.logged_in = good
    a.detail = (detail or "")[:2000]
    a.checked_at = now
    a.last_checked_at = now
    a.status = status_of(good, bool(a.session_enc))
    a.last_error = "" if good else (detail or "")[:2000]


def mark_collect_expired(db: Session, platform: str, detail: str, *, matches: Any = None) -> int:
    """采集那边碰到「凭据失效」：把管理员的这个平台的采集号标成 expired。

    matches(account) 可选：只标符合的（X：auth_token 和采集用的那个一样的号）。返回标了几个。调用方提交。"""
    n = 0
    for a in db.execute(select(SocialAccount).where(SocialAccount.platform == platform)).scalars():
        if not is_collect_account(a) or not a.session_enc or not owner_is_admin(db, a):
            continue
        if matches is not None:
            try:
                if not matches(a):
                    continue
            except Exception:  # noqa: BLE001 - 解不开的号不归它管
                continue
        record_check(a, False, detail)
        n += 1
    return n
# 内容类型 = CreateHub 任务的 kind。账号可以只收某几类（教程号只发教程片）。
KINDS: dict[str, str] = {
    "material": "素材视频",
    "daily": "日报视频",
    "tutorial": "教程视频",
    "upload": "上传素材包",
    "file": "文件做的",
    "article": "图文文章",
}
KEY_RE = re.compile(r"[a-z0-9_-]{1,32}")
SEARCH_KEY = "radar"  # 和 modules/browser/platforms.SEARCH_KEY 一致


def loads(text: str | None, default: Any) -> Any:
    try:
        v = json.loads(text or "")
        return v if isinstance(v, type(default)) else default
    except ValueError:
        return default


def account_out(a: SocialAccount) -> dict:
    return {
        "id": a.id,
        "platform": a.platform,
        "platform_label": ALL_PLATFORMS.get(a.platform, a.platform),
        "key": a.key,
        "name": a.name,
        "note": a.note or "",
        "kinds": loads(a.kinds, []),
        "tags": loads(a.tags, []),
        "auto": bool(a.auto),
        "is_default": bool(a.is_default),
        "logged_in": a.logged_in,
        "checked_at": a.checked_at.isoformat() if a.checked_at else None,
        "detail": a.detail or "",
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "owner_id": a.owner_id,
        # 保险箱里有没有这个号的登录态（不回传登录态本身）。
        "has_session": bool(a.session_enc),
        "session_at": a.session_at.isoformat() if a.session_at else None,
        "purpose": "collect" if is_collect_account(a) else "publish",
        "status": a.status if a.status in STATUSES else status_of(a.logged_in, bool(a.session_enc)),
        "last_checked_at": (a.last_checked_at or a.checked_at).isoformat() if (a.last_checked_at or a.checked_at) else None,
        "last_error": a.last_error or "",
        "media": platform_media(a.platform),
        "login_only": a.platform in LOGIN_ONLY_PLATFORMS,
    }


def owner_accounts(db: Session, owner_id: int | None) -> list[SocialAccount]:
    """某个人的内容能用的号：成员 → 成员自己的；管理员 / 没主人 → 管理员的（owner_id 为空或属于某个管理员）。"""
    rows = list(db.execute(select(SocialAccount).order_by(SocialAccount.id)).scalars())
    if owner_id is not None:
        owner = db.get(User, owner_id)
        if owner is None or owner.role != "admin":
            return [a for a in rows if a.owner_id == owner_id]
    admins = {u.id for u in db.execute(select(User).where(User.role == "admin")).scalars()}
    return [a for a in rows if a.owner_id is None or a.owner_id in admins]


def ensure_seeded(db: Session) -> None:
    """表是空的时候，按服务器上已有的四个 cookie（<平台>_main.json）建四个「主账号」。

    一直以来分发器都用 main 发；先把它们摆出来，老的行为在网页上看得见，而不是藏在后面。
    """
    if db.execute(select(SocialAccount.id).limit(1)).first():
        return
    for plat in PLATFORMS:
        db.add(SocialAccount(platform=plat, key="main", name="主账号", is_default=True, auto=True))
    db.flush()


def route(
    db: Session, conf: dict, *, title: str, summary: str = "", kind: str = "", platforms: list[str], mode: str | None = None,
    accounts: list[SocialAccount] | None = None, owner_id: int | None = None,
) -> dict:
    """一条视频在每个平台上发哪个号。

    先按规则筛：参与自动发布的、内容类型对得上的（账号没选内容类型就是什么都收）。
    筛完只剩一个就是它；还剩几个：mode=ai 让模型按账号定位挑，否则挑默认号。
    一个都不剩就退回这个平台的默认号，再没有就是 main——和以前的行为一样。
    返回 {平台: {id, key, name, reason}}。
    """
    mode = mode or str(conf.get("createhub_account_route") or "default")
    # accounts：只在这些号里挑（发布队列按内容的主人先筛过，2026-10-10）；不给就是全部。
    if accounts is None:
        accounts = list(db.execute(select(SocialAccount).order_by(SocialAccount.id)).scalars())
    out: dict[str, dict] = {}
    ask: dict[str, list[SocialAccount]] = {}
    for plat in platforms:
        # 搜索号（key=radar，需求雷达拿它去搜）从不拿来发布：搜得多了被风控，别连累发出去的内容。
        mine = [a for a in accounts if a.platform == plat and not is_collect_account(a)]
        cands = [a for a in mine if a.auto and (not loads(a.kinds, []) or kind in loads(a.kinds, []))]
        default = next((a for a in mine if a.is_default), None)
        if len(cands) == 1:
            a = cands[0]
            out[plat] = {"id": a.id, "key": a.key, "name": a.name, "reason": "这个平台只有它对得上"}
        elif cands and mode == "ai":
            ask[plat] = cands
        elif cands:
            a = next((c for c in cands if c.is_default), cands[0])
            out[plat] = {"id": a.id, "key": a.key, "name": a.name, "reason": "默认号" if a.is_default else "规则筛出的第一个"}
        elif default:
            out[plat] = {"id": default.id, "key": default.key, "name": default.name, "reason": "没有对得上的号，用默认号"}
        else:
            out[plat] = {"id": None, "key": "main", "name": "main", "reason": "这个平台还没建账号，用 main"}

    if ask:
        picked = _ai_pick(conf, title=title, summary=summary, kind=kind, ask=ask, owner_id=owner_id)
        for plat, cands in ask.items():
            key, reason = picked.get(plat, (None, ""))
            a = next((c for c in cands if c.key == key), None)
            if a is None:
                a = next((c for c in cands if c.is_default), cands[0])
                reason = reason or "AI 没给出能用的选择，用默认号"
            out[plat] = {"id": a.id, "key": a.key, "name": a.name, "reason": reason or "AI 挑的"}
    return out


AI_SYSTEM = """你在给短视频挑发布账号。每个平台给了几个候选账号，各有定位和属性。
按视频的内容挑最合适的那个号：内容方向、受众、风格对得上的优先；都差不多就挑定位最宽泛的。
只输出 JSON：{"平台名": {"key": "账号 key", "reason": "一句话理由"}}"""


def _ai_pick(conf: dict, *, title: str, summary: str, kind: str, ask: dict[str, list[SocialAccount]], owner_id: int | None = None) -> dict[str, tuple[str, str]]:
    lines = [f"视频标题：{title}", f"内容类型：{KINDS.get(kind, kind or '未知')}"]
    if summary:
        lines.append(f"内容摘要：{summary[:1500]}")
    for plat, cands in ask.items():
        lines.append(f"\n## {plat}（{ALL_PLATFORMS.get(plat, plat)}）")
        for a in cands:
            tags = "，".join(f"{k}={v}" if v else k for k, v in loads(a.tags, []))
            lines.append(f"- key={a.key} 名字={a.name} 定位={a.note or '（没写）'}{f' 属性：{tags}' if tags else ''}")
    try:
        raw = llm.chat(
            [{"role": "system", "content": AI_SYSTEM}, {"role": "user", "content": "\n".join(lines)}],
            conf, owner_id=owner_id, model_key="pain_model", purpose="account_route", temperature=0.1, timeout=90.0,
        )
        data = llm.parse_json(raw)
    except llm.LLMUnavailable as exc:
        logger.warning("account routing by AI failed: %s", exc)
        return {}
    out: dict[str, tuple[str, str]] = {}
    if isinstance(data, dict):
        for plat, v in data.items():
            if isinstance(v, dict) and isinstance(v.get("key"), str):
                out[plat] = (v["key"], str(v.get("reason") or "")[:200])
    return out
