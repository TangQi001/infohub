"""测试用：多用户阅读侧（2026-12-05）需要的表、一个管理员，以及把现有源都挂到他名下。

只建了 Feed / Entry 两张表、直接挂 router 的老测试，在 setUp 里调 ``own_all(engine, db)`` 即可：
没有登录态时接口按主管理员算（services/tenancy.uid_of），他订着所有源，行为和单人时代一致。
"""
from __future__ import annotations

from app.models import (
    AppSetting, BillingEvent, ChannelModule, EntryState, FeedSubscription, Feed, Folder, Membership, RedeemCode,
    UsageCounter, User,
)
from app.services import tenancy

TABLES = (User, Folder, ChannelModule, FeedSubscription, EntryState, Membership, RedeemCode, BillingEvent,
          UsageCounter, AppSetting)


def ensure_tables(engine) -> None:
    for model in TABLES:
        model.__table__.create(engine, checkfirst=True)


def make_admin(db, username: str = "admin") -> int:
    user = db.query(User).filter(User.username == username).one_or_none()
    if user is None:
        user = User(username=username, password_hash="x", role="admin")
        db.add(user)
        db.flush()
    return user.id


def own_all(engine, db, username: str = "admin") -> int:
    """建表、建管理员、给每个还没被他订的源建订阅（拷贝源上的个人字段）。返回管理员 id。"""
    ensure_tables(engine)
    uid = make_admin(db, username)
    for feed in db.query(Feed).all():
        if tenancy.get_sub(db, uid, feed.id) is None:
            db.add(FeedSubscription(
                user_id=uid, feed_id=feed.id, folder=feed.folder, sort_order=feed.sort_order or 0,
                is_favorite=bool(feed.is_favorite), icon=feed.icon_url, module_id=feed.module_id,
                is_active=bool(feed.is_active if feed.is_active is not None else True),
                pain_scan=bool(feed.pain_scan), ai_page_enabled=bool(feed.ai_page_enabled),
                ai_page_prompt=feed.ai_page_prompt,
            ))
    db.flush()
    return uid
