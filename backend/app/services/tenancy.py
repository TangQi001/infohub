"""多用户阅读侧（2026-12-05）：订阅源全站共享，订阅关系和已读/收藏按人记。

* ``Feed`` 是「源」本身，全站按 (kind, external_id) 唯一，worker 只抓一次；翻译、AI 页面、
  痛点分数存在 Entry 上，所有订阅者共用。
* ``FeedSubscription`` 是某个人订了某个源：分组、排序、图标、模块、开关都在这里。
* ``EntryState`` 是某个人对某条的已读/收藏；没有行 = 未读、未收藏。

``Feed`` 上原有的 folder / sort_order / icon_url / module_id / ai_page_prompt 列保留，作为
**主管理员**（id 最小的管理员，旧数据的主人）那份订阅的镜像——日报分组、AI 页面的源提示词、
PublishHub 的日报源这些按 Feed 读的老代码因此不用改。
``Feed.is_active`` / ``pain_scan`` / ``ai_page_enabled`` 由 ``sync_feed_flags`` 按订阅汇总：
有人开着才抓；只有管理员/创作者开着才在后台烧 AI。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import and_, delete, exists, func, insert, literal, or_, select, update
from sqlalchemy.orm import Session

from ..models import (
    AppSetting,
    ChannelModule,
    Entry,
    EntryState,
    Feed,
    FeedSubscription,
    Folder,
    Membership,
    User,
)

log = logging.getLogger(__name__)

MIGRATED_KEY = "multitenant_migrated"


# ------------------------------------------------------------------ who
def primary_admin_id(db: Session) -> int | None:
    """旧数据的主人：id 最小的管理员（停用的也算——数据归属不随登录状态变）。"""
    return db.scalar(select(func.min(User.id)).where(User.role == "admin"))


def uid_of(request, db: Session) -> int:
    """接口里当前用户的 id；runner（宿主机脚本，没有 user_id）当主管理员。"""
    principal = getattr(request.state, "principal", None)
    uid = getattr(principal, "user_id", None)
    if uid is None:
        uid = primary_admin_id(db)
    if uid is None:
        from fastapi import HTTPException
        raise HTTPException(401, "请先登录")
    return uid


def privileged_users():
    """管理员或会员没过期的用户 id（子查询）：能在后台为他们烧 AI 的人。"""
    now = datetime.now(timezone.utc)
    member = select(Membership.user_id).where(Membership.expires_at > now)
    return select(User.id).where(or_(User.role == "admin", User.id.in_(member)))


# ------------------------------------------------------------------ queries
def my_feed_ids(uid: int):
    return select(FeedSubscription.feed_id).where(FeedSubscription.user_id == uid)


def sub_join(uid: int):
    """select(...).join(FeedSubscription, sub_join(uid))：只留我订了的源。"""
    return and_(FeedSubscription.feed_id == Feed.id, FeedSubscription.user_id == uid)


def state_join(uid: int):
    """.outerjoin(EntryState, state_join(uid))：我对这条的状态，没有就是 NULL。"""
    return and_(EntryState.entry_id == Entry.id, EntryState.user_id == uid)


def unread():
    """配合 state_join 用：没有状态行或 is_read 为假。"""
    return or_(EntryState.is_read.is_(None), EntryState.is_read.is_(False))


def starred():
    return EntryState.is_starred.is_(True)


def get_sub(db: Session, uid: int, feed_id: int) -> FeedSubscription | None:
    return db.scalar(select(FeedSubscription).where(
        FeedSubscription.user_id == uid, FeedSubscription.feed_id == feed_id))


def state_of(db: Session, uid: int, entry_id: int) -> EntryState | None:
    return db.get(EntryState, (uid, entry_id))


def states_for(db: Session, uid: int, entry_ids) -> dict[int, EntryState]:
    ids = list({int(i) for i in entry_ids})
    if not ids:
        return {}
    rows = db.execute(select(EntryState).where(EntryState.user_id == uid, EntryState.entry_id.in_(ids))).scalars()
    return {s.entry_id: s for s in rows}


def upsert_states(db: Session, uid: int, entry_ids, **values) -> int:
    """把这些条目的已读/收藏设成 values（is_read / is_starred），没有行就建。返回实际变了几条。"""
    ids = list({int(i) for i in entry_ids})
    if not ids or not values:
        return 0
    if len(ids) > 1000:  # 参数个数有上限：分批
        return sum(upsert_states(db, uid, ids[i:i + 1000], **values) for i in range(0, len(ids), 1000))
    now = datetime.now(timezone.utc)
    existing = states_for(db, uid, ids)
    changed = 0
    for col, value in values.items():
        changed = max(changed, sum(1 for i in ids if bool(getattr(existing.get(i), col, False)) != bool(value)))
    # 已有的行一次 UPDATE；没有的行只有要设成「真」时才需要建（缺行本来就是假）。
    if existing:
        db.execute(
            update(EntryState)
            .where(EntryState.user_id == uid, EntryState.entry_id.in_(list(existing)))
            .values(**values, updated_at=now)
        )
    missing = [i for i in ids if i not in existing]
    if missing and any(values.values()):
        rows = [{"user_id": uid, "entry_id": i, "is_read": False, "is_starred": False, **values, "updated_at": now}
                for i in missing]
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as pg_insert
            stmt = pg_insert(EntryState).values(rows)
            stmt = stmt.on_conflict_do_update(index_elements=["user_id", "entry_id"],
                                              set_={**{k: getattr(stmt.excluded, k) for k in values}, "updated_at": now})
        elif dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert as lite_insert
            stmt = lite_insert(EntryState).values(rows)
            stmt = stmt.on_conflict_do_update(index_elements=["user_id", "entry_id"],
                                              set_={**{k: getattr(stmt.excluded, k) for k in values}, "updated_at": now})
        else:  # pragma: no cover
            stmt = insert(EntryState).values(rows)
        db.execute(stmt)
    return changed


def mark_read_where(db: Session, uid: int, matching) -> int:
    """「全部标为已读」：matching 是 select(Entry.id) 并且已经 outerjoin 了 EntryState（state_join）。

    两条语句：已有状态行的就地改；没有的整批 INSERT ... SELECT。不经过 Python 列表，上万条也只两趟。
    """
    now = datetime.now(timezone.utc)
    ids = matching.subquery()
    changed = db.execute(
        update(EntryState)
        .where(EntryState.user_id == uid, EntryState.entry_id.in_(select(ids.c.id)), EntryState.is_read.is_(False))
        .values(is_read=True, updated_at=now)
    ).rowcount or 0
    fresh = matching.where(EntryState.entry_id.is_(None)).with_only_columns(
        literal(uid).label("user_id"), Entry.id, literal(True), literal(False), literal(now),
    )
    # INSERT ... SELECT 的 rowcount 驱动不一定给（psycopg 给 -1）：先数一遍。
    to_insert = db.scalar(select(func.count()).select_from(fresh.subquery())) or 0
    if to_insert:
        db.execute(insert(EntryState).from_select(
            ["user_id", "entry_id", "is_read", "is_starred", "updated_at"], fresh))
    return max(changed, 0) + to_insert


# ------------------------------------------------------------------ feed flags
def sync_feed_flags(db: Session, feed_id: int) -> None:
    """按订阅汇总 Feed 上的三个开关。调用前先 flush 订阅的改动。"""
    db.flush()
    feed = db.get(Feed, feed_id)
    if feed is None:
        return
    subs = select(FeedSubscription).where(FeedSubscription.feed_id == feed_id)
    active = db.scalar(select(exists(subs.where(FeedSubscription.is_active.is_(True)))))
    priv = FeedSubscription.user_id.in_(privileged_users())
    pain = db.scalar(select(exists(subs.where(FeedSubscription.is_active.is_(True), FeedSubscription.pain_scan.is_(True), priv))))
    ai_page = db.scalar(select(exists(subs.where(FeedSubscription.ai_page_enabled.is_(True), priv))))
    if bool(active) and not feed.is_active:
        feed.error_count = 0
        feed.last_error = None
    feed.is_active = bool(active)
    feed.pain_scan = bool(pain)
    feed.ai_page_enabled = bool(ai_page)


def mirror_to_feed(db: Session, sub: FeedSubscription) -> None:
    """主管理员的订阅改了，同步到 Feed 上的镜像列（见模块说明）。"""
    if sub.user_id != primary_admin_id(db):
        return
    feed = db.get(Feed, sub.feed_id)
    if feed is None:
        return
    if sub.title:
        feed.title = sub.title
    feed.folder = sub.folder
    feed.sort_order = sub.sort_order
    feed.is_favorite = sub.is_favorite
    feed.icon_url = sub.icon
    feed.module_id = sub.module_id
    feed.ai_page_prompt = sub.ai_page_prompt


def next_order(db: Session, uid: int, folder: str | None) -> int:
    last = db.scalar(select(func.max(FeedSubscription.sort_order)).where(
        FeedSubscription.user_id == uid, FeedSubscription.folder.is_not_distinct_from(folder)))
    return (last or 0) + 1


def ensure_folder(db: Session, uid: int, name: str) -> Folder:
    """按名字取我的分组，没有就建一个排到最后。"""
    from sqlalchemy.exc import IntegrityError
    name = name.strip()
    found = db.scalar(select(Folder).where(Folder.owner_id == uid, Folder.name == name))
    if found is not None:
        return found
    last = db.scalar(select(func.max(Folder.sort_order)).where(Folder.owner_id == uid))
    folder = Folder(owner_id=uid, name=name, sort_order=(last or 0) + 1)
    try:
        with db.begin_nested():
            db.add(folder)
            db.flush()
    except IntegrityError:
        existing = db.scalar(select(Folder).where(Folder.owner_id == uid, Folder.name == name))
        if existing is None:
            raise
        return existing
    return folder


def subscribe(
    db: Session, uid: int, feed: Feed, *, title: str | None = None, folder: str | None = None,
    is_active: bool = True, pain_scan: bool = False, ai_page_enabled: bool = False,
    module_id: int | None = None, sort_order: int | None = None,
) -> FeedSubscription:
    """让 uid 订上这个源（已经订了就原样返回）。不 commit。"""
    db.flush()
    sub = get_sub(db, uid, feed.id)
    if sub is not None:
        return sub
    folder = (folder or "").strip() or None
    if folder:
        ensure_folder(db, uid, folder)
    sub = FeedSubscription(
        user_id=uid, feed_id=feed.id, title=(title or "").strip() or None, folder=folder,
        sort_order=next_order(db, uid, folder) if sort_order is None else sort_order,
        is_active=is_active, pain_scan=pain_scan, ai_page_enabled=ai_page_enabled, module_id=module_id,
    )
    db.add(sub)
    db.flush()
    mirror_to_feed(db, sub)
    sync_feed_flags(db, feed.id)
    return sub


def unsubscribe(db: Session, sub: FeedSubscription) -> bool:
    """删掉这份订阅；没人订了就连源一起删（等于原来单人时的删除）。返回源是否被删。"""
    feed_id = sub.feed_id
    db.delete(sub)
    db.flush()
    left = db.scalar(select(func.count(FeedSubscription.id)).where(FeedSubscription.feed_id == feed_id))
    if not left:
        feed = db.get(Feed, feed_id)
        if feed is not None:
            db.delete(feed)
        return True
    sync_feed_flags(db, feed_id)
    return False


def count_subs(db: Session, uid: int) -> int:
    return int(db.scalar(select(func.count(FeedSubscription.id)).where(FeedSubscription.user_id == uid)) or 0)


def ensure_admin_subscription(db: Session, feed: Feed, folder: str | None = None) -> None:
    """内部源（运营日报之类）也要挂在主管理员名下，不然阅读器里看不到。"""
    admin = primary_admin_id(db)
    if admin is None or feed.id is None:
        return
    if get_sub(db, admin, feed.id) is None:
        subscribe(db, admin, feed, folder=folder if folder is not None else feed.folder,
                  is_active=feed.is_active, pain_scan=feed.pain_scan,
                  ai_page_enabled=bool(feed.ai_page_enabled), module_id=feed.module_id)


# ------------------------------------------------------------------ migration
def migrate(db: Session) -> dict | None:
    """一次性：把单人时代的数据全部挂到主管理员名下。跑过就不再跑（AppSetting 标记）。"""
    if db.get(AppSetting, MIGRATED_KEY) is not None:
        return None
    admin = primary_admin_id(db)
    if admin is None:
        # 还没有管理员（全新安装，bootstrap 之前）：没有旧数据可挂，下次启动再看。
        if db.scalar(select(func.count(Feed.id))):
            return None
        db.add(AppSetting(key=MIGRATED_KEY, value="empty"))
        return {"subscriptions": 0, "states": 0}
    have = set(db.execute(select(FeedSubscription.feed_id).where(FeedSubscription.user_id == admin)).scalars())
    subs = 0
    for feed in db.execute(select(Feed)).scalars():
        if feed.id in have or feed.external_id == "__seeded__":
            continue
        db.add(FeedSubscription(
            user_id=admin, feed_id=feed.id, title=None, folder=feed.folder, sort_order=feed.sort_order or 0,
            is_favorite=bool(feed.is_favorite), icon=feed.icon_url, module_id=feed.module_id,
            is_active=bool(feed.is_active), pain_scan=bool(feed.pain_scan),
            ai_page_enabled=bool(feed.ai_page_enabled), ai_page_prompt=feed.ai_page_prompt,
        ))
        subs += 1
    db.execute(update(Folder).where(Folder.owner_id.is_(None)).values(owner_id=admin))
    db.execute(update(ChannelModule).where(ChannelModule.owner_id.is_(None)).values(owner_id=admin))
    already = select(EntryState.entry_id).where(EntryState.user_id == admin)
    picked = select(
        literal(admin).label("user_id"), Entry.id, Entry.is_read, Entry.is_starred,
        literal(datetime.now(timezone.utc)),
    ).where(or_(Entry.is_read.is_(True), Entry.is_starred.is_(True)), Entry.id.not_in(already))
    copied = db.scalar(select(func.count()).select_from(picked.subquery())) or 0
    db.execute(insert(EntryState).from_select(
        ["user_id", "entry_id", "is_read", "is_starred", "updated_at"], picked))
    seeded = db.get(AppSetting, "channel_modules_seeded")
    if seeded is not None and db.get(AppSetting, f"channel_modules_seeded:{admin}") is None:
        db.add(AppSetting(key=f"channel_modules_seeded:{admin}", value=seeded.value))
    db.add(AppSetting(key=MIGRATED_KEY, value=datetime.now(timezone.utc).isoformat()))
    out = {"subscriptions": subs, "states": copied}
    log.info("multitenant migration: %s", out)
    return out


def delete_user_data(db: Session, uid: int) -> None:
    """删用户时：订阅逐个退（没人订的源跟着删），分组和模块删掉；条目状态由外键级联。"""
    for sub in list(db.execute(select(FeedSubscription).where(FeedSubscription.user_id == uid)).scalars()):
        unsubscribe(db, sub)
    db.execute(delete(Folder).where(Folder.owner_id == uid))
    db.execute(delete(ChannelModule).where(ChannelModule.owner_id == uid))
