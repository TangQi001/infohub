"""需求雷达里要开浏览器搜的两类源，在 browser 容器里抓（2026-10-10）。

- xhs_search：小红书搜索，external_id 就是搜索词（原来走 xiaohongshu-mcp）。
- social_search：国内平台搜索，external_id 写成「平台:搜索词」，平台是 douyin / bilibili / kuaishou /
  xiaohongshu（也认 dy / bili / ks / xhs）。原来的 mediacrawler 源第一次启动时自动改成这一类。

worker 容器里没有 Chromium，这两类它不碰；这里每 5 分钟看一眼哪些源到点了（间隔在设置页），
同一个平台的词开一个浏览器按顺序搜，词和词之间停 8~15 秒。一个词碰壁（要登录、要验证）就停掉这个平台本轮
剩下的词——再搜也是同一堵墙，还会让号被记得更狠。抓到的条目、出错记录走和别的源同一套（collectors/base.run_collector）。
"""
from __future__ import annotations

import asyncio
import logging
import random
import time

from sqlalchemy import select, update

from ...collectors.base import Collector, EntryDraft, TransientFetchError, fetched_recently, run_collector
from ...db import session_scope
from ...models import Feed, FeedKind, SocialAccount, User
from ...services import runtime_settings
from ...services.accounts import is_collect_account
from . import sessions
from .search import ADAPTERS, ALIASES, SearchSession, to_drafts

log = logging.getLogger("infohub.collect")

KINDS = (FeedKind.xhs_search, FeedKind.social_search)
GAP_KEY = {FeedKind.xhs_search: "xhs_search_interval_minutes", FeedKind.social_search: "social_search_interval_minutes"}
MC_PLATFORMS = {"xhs": "xiaohongshu", "dy": "douyin", "bili": "bilibili", "ks": "kuaishou"}
# 「暂时不可用」不更新 last_fetched_at（别的源也是这样，见 collectors/base.run_collector），
# 所以这里自己记退避：碰壁的平台 6 小时内不再搜，单个词出错 1 小时内不再搜。只在进程里记，重启就清。
WALL_BACKOFF = 6 * 3600
FEED_BACKOFF = 3600
_walled_until: dict[str, float] = {}
_feed_retry_at: dict[int, float] = {}


class _Result(Collector):
    """把已经搜好的结果（或碰到的错）交给 run_collector 记账。"""

    def __init__(self, kind: FeedKind, outcome: list[EntryDraft] | Exception) -> None:
        self.kind = kind.value
        self.min_gap_key = GAP_KEY[kind]
        self.outcome = outcome

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def target(feed: Feed) -> tuple[str, str]:
    """(平台, 搜索词)。"""
    ext = (feed.external_id or "").strip()
    if feed.kind is FeedKind.xhs_search:
        return "xiaohongshu", ext
    plat, _, kw = ext.partition(":")
    plat = ALIASES.get(plat.strip().lower(), "")
    if not plat or not kw.strip():
        raise ValueError("国内平台搜索源要写成「平台:搜索词」，平台是 douyin / bilibili / kuaishou / xiaohongshu")
    return plat, kw.strip()


def search_state(db, platform: str) -> dict | None:
    """搜索用哪个号：管理员的采集号（purpose=collect）优先，再是管理员的默认号；都没有登录态就不登录去搜。"""
    admins = {u.id for u in db.execute(select(User).where(User.role == "admin")).scalars()}
    rows = [a for a in db.execute(select(SocialAccount).where(SocialAccount.platform == platform)).scalars()
            if a.session_enc and (a.owner_id is None or a.owner_id in admins) and a.logged_in is not False]
    rows.sort(key=lambda a: (not is_collect_account(a), not a.is_default, a.id))
    for a in rows:
        try:
            return sessions.load_state(a)
        except Exception as exc:  # noqa: BLE001 - 解不开就换下一个
            log.warning("search account %s/%s unusable: %s", a.platform, a.key, exc)
    return None


def migrate_mediacrawler(db) -> int:
    """mediacrawler 源（external_id 形如 xhs:search:AI 工具）改成 social_search（xiaohongshu:AI 工具）。"""
    n = 0
    for f in db.execute(select(Feed).where(Feed.kind == FeedKind.mediacrawler)).scalars():
        parts = (f.external_id or "").split(":", 2)
        plat = MC_PLATFORMS.get(parts[0]) if parts else None
        kw = parts[2] if len(parts) == 3 and parts[1] == "search" else ""
        new_id = f"{plat}:{kw}" if plat and kw else None
        clash = new_id and db.execute(select(Feed.id).where(Feed.kind == FeedKind.social_search, Feed.external_id == new_id)).first()
        if not new_id or clash:
            f.is_active = False
            f.last_error = "MediaCrawler 已经拿掉了；这个源换不成国内平台搜索（只支持搜索类），已停用"
            continue
        db.execute(update(Feed).where(Feed.id == f.id).values(kind=FeedKind.social_search, external_id=new_id))
        n += 1
    return n


async def collect_pass() -> int:
    with session_scope() as db:
        conf = runtime_settings.load(db)
        due: dict[str, list[tuple[int, FeedKind, str]]] = {}
        for f in db.execute(select(Feed).where(Feed.kind.in_(KINDS), Feed.is_active.is_(True)).order_by(Feed.id)).scalars():
            if fetched_recently(_Result(f.kind, []), f, conf) or _feed_retry_at.get(f.id, 0) > time.time():
                continue
            try:
                plat, kw = target(f)
            except ValueError as exc:
                run_collector(db, _Result(f.kind, exc), f)
                continue
            if _walled_until.get(plat, 0) > time.time():
                continue
            due.setdefault(plat, []).append((f.id, f.kind, kw))
        states = {plat: search_state(db, plat) for plat in due}
    if not due:
        return 0
    per_query = max(1, min(int(conf.get("social_search_per_query") or 20), 50))
    details = max(0, int(conf.get("xhs_search_details") or 0))
    headless = bool(conf.get("publish_headless"))
    total = 0
    for plat, items in due.items():
        log.info("search pass %s: %d keyword(s)", plat, len(items))
        handled: set[int] = set()
        try:
            async with SearchSession(plat, states[plat], headless=headless) as s:
                for i, (fid, kind, kw) in enumerate(items):
                    if i:
                        await asyncio.sleep(8 + random.random() * 7)
                    try:
                        hits = await s.search(kw, limit=per_query, details=details if plat == "xiaohongshu" else 0)
                        prefix = "xhs:" if kind is FeedKind.xhs_search else f"{plat}:"
                        outcome: list[EntryDraft] | Exception = to_drafts(plat, kw, hits, id_prefix=prefix)
                    except TransientFetchError as exc:
                        outcome = exc
                    except Exception as exc:  # noqa: BLE001 - 页面超时之类，记成暂时不可用
                        outcome = TransientFetchError(f"{type(exc).__name__}: {str(exc)[:300]}")
                    handled.add(fid)
                    if isinstance(outcome, Exception):
                        _feed_retry_at[fid] = time.time() + FEED_BACKOFF
                    with session_scope() as db:
                        feed = db.get(Feed, fid)
                        if feed is not None:
                            if not feed.site_url:
                                feed.site_url = ADAPTERS[plat].search_url(kw)
                            total += run_collector(db, _Result(kind, outcome), feed)
                    if isinstance(outcome, TransientFetchError) and any(
                            w in str(outcome) for w in ("登录", "验证", "风控")):
                        log.warning("search %s walled, pausing it for %dh: %s", plat, WALL_BACKOFF // 3600, outcome)
                        _walled_until[plat] = time.time() + WALL_BACKOFF
                        break
        except Exception as exc:  # noqa: BLE001 - 进不去（没号、没登录、浏览器起不来）：这个平台所有到点的词都记一下
            if not isinstance(exc, TransientFetchError):
                log.exception("search %s: session failed", plat)
                exc = TransientFetchError(f"浏览器没起来：{type(exc).__name__}: {str(exc)[:200]}")
            _walled_until[plat] = time.time() + (WALL_BACKOFF if "登录" in str(exc) else FEED_BACKOFF)
            with session_scope() as db:
                for fid, kind, _ in items:
                    if fid in handled:
                        continue  # 关浏览器时才出的错：已经搜完的词不改它们的记录
                    feed = db.get(Feed, fid)
                    if feed is not None:
                        run_collector(db, _Result(kind, exc), feed)
    log.info("search pass done: %d new entries", total)
    return total
