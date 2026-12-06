from __future__ import annotations

import json
import logging
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from email.utils import format_datetime
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update, and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..collectors.base import EntryDraft, upsert_entries
from ..config import settings
from ..db import get_db
from ..models import (
    ChannelModule,
    CreateTask,
    CreateTaskKind,
    CreateTaskStatus,
    DailyReport,
    Entry,
    EntryState,
    Feed,
    FeedKind,
    FeedSubscription,
    Folder,
    ReportStatus,
    User,
)
from ..services import auth as authsvc
from ..services import billing, tenancy
from ..services import ai_pages, user_preferences, createhub, design_images, desk, flows, heartbeat, llm, pipelines, presets, report_pdf, reports, runtime_settings
from .auth import principal_of
from ..services.ai import SummaryUnavailable, summarise
from ..services.translate import TranslationUnavailable, article_text, single_ai_call, translate, translate_article
from ..services.auto_translate import _TITLE_IS_IDENTIFIER_KINDS as _IDENTIFIER_KINDS, identifier_gloss, should_translate_title
from ..services.webpages import PageFetchError, effective_content
from ..services.webpages.queue import enqueue as enqueue_page
from ..services.webpages.network import validate_url

router = APIRouter()

logger = logging.getLogger(__name__)


def _record_flow_event(db: Session, kind: str, context: dict) -> None:
    """日报生成完 / 收藏一篇：给有这种触发的视频管线记 pending 运行（services/flows.py）。

    包一层保存点、吞掉异常：管线那边出什么错，都不能让提交日报、点收藏这个请求失败。
    """
    try:
        with db.begin_nested():
            runs = flows.record_event(db, kind, context)
        if runs:
            logger.info("flow event %s %s: %d pending run(s)", kind, context, len(runs))
    except Exception:  # noqa: BLE001
        logger.exception("could not record flow event %s %s", kind, context)


def _loads(raw: str | None) -> dict | None:
    """Stored JSON text -> dict, never raising into a response.

    A row written by an older build, or by a model that produced something odd,
    should degrade to "no verdict shown" rather than 500 the whole timeline.
    """
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


# --------------------------------------------------------------------- schemas
class FeedIn(BaseModel):
    kind: FeedKind
    external_id: str = Field(min_length=1, max_length=500, description="RSS 地址、X 用户名/账号链接、X 搜索词或审美站点标识")
    title: str | None = Field(default=None, max_length=300)
    folder: str | None = Field(default=None, max_length=120)
    is_active: bool = True
    pain_scan: bool | None = None
    ai_page_enabled: bool | None = None
    module_id: int | None = Field(default=None, ge=1)


class FeedOut(BaseModel):
    id: int
    kind: FeedKind
    external_id: str
    title: str
    site_url: str | None
    folder: str | None
    is_active: bool
    sort_order: int
    pain_scan: bool
    ai_page_enabled: bool = False
    ai_page_prompt: str | None = None
    is_favorite: bool = False
    # 自己设的图标：一个 emoji，或者一张图片的地址。空就用网站的 favicon / 来源类型的默认图标。
    icon: str | None = None
    module_id: int | None = None
    unread: int
    last_fetched_at: datetime | None
    last_error: str | None


def _feed_out(feed: Feed, sub: FeedSubscription | None = None, unread: int = 0) -> FeedOut:
    """源 + 我的订阅合并成一行。id 仍是 feed_id，所以前端的 Feed 类型不用变。"""
    s = sub
    return FeedOut(
        id=feed.id, kind=feed.kind, external_id=feed.external_id,
        title=(s.title if s is not None and s.title else feed.title),
        site_url=feed.site_url, folder=s.folder if s is not None else feed.folder,
        # 源被 worker 的退避停掉时也显示成关着；用户再打开会清掉报错计数。
        is_active=bool(feed.is_active and (s.is_active if s is not None else True)),
        sort_order=s.sort_order if s is not None else feed.sort_order,
        pain_scan=bool(s.pain_scan if s is not None else feed.pain_scan),
        ai_page_enabled=bool(s.ai_page_enabled if s is not None else feed.ai_page_enabled),
        ai_page_prompt=s.ai_page_prompt if s is not None else feed.ai_page_prompt,
        is_favorite=bool(s.is_favorite if s is not None else feed.is_favorite),
        icon=(s.icon if s is not None else feed.icon_url) or None,
        module_id=s.module_id if s is not None else feed.module_id, unread=unread,
        last_fetched_at=feed.last_fetched_at, last_error=feed.last_error,
    )


class EntryOut(BaseModel):
    id: int
    feed_id: int
    feed_title: str
    feed_kind: FeedKind
    title: str
    title_translated: str | None
    url: str | None
    author: str | None
    content_html: str | None
    content_text: str | None
    page_status: str | None = None
    page_error: str | None = None
    page_fetched_at: datetime | None = None
    page_final_url: str | None = None
    page_method: str | None = None
    translation_is_partial: bool = False
    translation_target_lang: str | None = None
    summary: str | None
    ai_page: ai_pages.ReadingPage | None = None
    ai_page_enabled: bool = False
    ai_page_status: str | None = None
    ai_page_error: str | None = None
    ai_page_model: str | None = None
    ai_page_generated_at: datetime | None = None
    ai_page_prompt: str | None = None
    ai_page_feed_prompt: str | None = None
    source_text_chars: int = 0
    source_image_count: int = 0
    source_excerpt: str | None = None
    translation: str | None
    published_at: datetime
    is_read: bool
    is_starred: bool
    pain_score: int | None = None
    pain: dict | None = None
    # Set when this PATCH just queued the entry as CreateHub material, so the
    # UI can confirm the star did something without a second round trip.
    create_task: dict | None = None


def _entry_out(entry: Entry, feed: Feed, state: EntryState | None = None, sub: FeedSubscription | None = None) -> EntryOut:
    html, text = effective_content(entry)
    body = article_text(text, html)
    if feed.kind == FeedKind.design:
        html = design_images.local_html(entry.content_html)
    try:
        ai_page = ai_pages.ReadingPage.model_validate_json(entry.ai_page_json) if entry.ai_page_json else None
    except ValueError:
        ai_page = None
    if ai_page is not None:
        from ..services.ai_page_html import fallback, sanitize
        source = ai_pages.source_for(entry, feed, {})
        ai_page.html = sanitize(ai_page.html, source) if ai_page.html else fallback(ai_page, source)
    return EntryOut(
        id=entry.id, feed_id=entry.feed_id, feed_title=(sub.title if sub is not None and sub.title else feed.title),
        feed_kind=feed.kind,
        title=entry.title, title_translated=entry.title_translated,
        url=entry.url, author=entry.author, content_html=html,
        content_text=body or None,
        page_status=entry.page_status, page_error=entry.page_error,
        page_fetched_at=entry.page_fetched_at, page_final_url=entry.page_final_url,
        page_method=entry.page_method,
        translation_is_partial=bool(entry.translation) and (
            (entry.translation_source_chars if entry.translation_source_chars is not None else 4000)
            < len(body or (entry.title or "").strip())
        ),
        translation_target_lang=entry.translation_target_lang,
        summary=entry.summary, translation=entry.translation,
        ai_page=ai_page, ai_page_enabled=bool(sub.ai_page_enabled if sub is not None else feed.ai_page_enabled),
        ai_page_status=entry.ai_page_status, ai_page_error=entry.ai_page_error,
        ai_page_model=entry.ai_page_model, ai_page_generated_at=entry.ai_page_generated_at,
        ai_page_prompt=entry.ai_page_prompt, ai_page_feed_prompt=feed.ai_page_prompt,
        source_text_chars=len(body),
        source_image_count=len(re.findall(r'<img\b', html or '', flags=re.I)),
        source_excerpt=article_text(entry.content_text, entry.content_html) if feed.kind == FeedKind.github_trending else None,
        published_at=entry.published_at,
        is_read=bool(state.is_read) if state is not None else False,
        is_starred=bool(state.is_starred) if state is not None else False,
        pain_score=entry.pain_score, pain=_loads(entry.pain_json),
    )


# The old preset is retired. Keep its rows for recovery while excluding the
# preset's posts from normal reader views and stopping automated collection.
LEGACY_RADAR_FOLDER = "需求雷达"
# 多用户后分组在订阅上：用之前先 join FeedSubscription（tenancy.sub_join）。
READER_FEEDS = FeedSubscription.folder.is_distinct_from(LEGACY_RADAR_FOLDER)


def retire_legacy_radar(db: Session) -> None:
    db.execute(
        update(Feed)
        .where(Feed.folder == LEGACY_RADAR_FOLDER, or_(Feed.is_active.is_(True), Feed.pain_scan.is_(True)))
        .values(is_active=False, pain_scan=False)
    )
    db.execute(
        update(FeedSubscription)
        .where(FeedSubscription.folder == LEGACY_RADAR_FOLDER,
               or_(FeedSubscription.is_active.is_(True), FeedSubscription.pain_scan.is_(True)))
        .values(is_active=False, pain_scan=False)
    )


def _uid(request: Request, db: Session) -> int:
    return tenancy.uid_of(request, db)


def _is_admin(request: Request) -> bool:
    """管理员或 runner。没有 principal（单元测试直接挂路由）也按管理员算。"""
    p = getattr(request.state, "principal", None)
    return p is None or bool(getattr(p, "is_admin", False))


def _require_privileged(db: Session, uid: int) -> None:
    """后台持续烧 AI 的开关（痛点扫描、源级 AI 页面）只给管理员和创作者。"""
    if not billing.is_creator(db, uid):
        raise HTTPException(402, f"{billing.CREATOR_REQUIRED}才能打开后台 AI 处理")


def _my_feed(db: Session, uid: int, feed_id: int) -> tuple[Feed, FeedSubscription]:
    row = db.execute(
        select(Feed, FeedSubscription).join(FeedSubscription, tenancy.sub_join(uid)).where(Feed.id == feed_id)
    ).first()
    if row is None:
        raise HTTPException(404, "没有这个订阅")
    return row[0], row[1]


def _unread_counts(db: Session, uid: int, feed_id: int | None = None) -> dict[int, int]:
    stmt = (
        select(Entry.feed_id, func.count(Entry.id))
        .outerjoin(EntryState, tenancy.state_join(uid))
        .where(Entry.feed_id.in_(tenancy.my_feed_ids(uid)), tenancy.unread())
        .group_by(Entry.feed_id)
    )
    if feed_id is not None:
        stmt = stmt.where(Entry.feed_id == feed_id)
    return dict(db.execute(stmt).all())


# ----------------------------------------------------------------------- feeds
@router.get("/feeds", response_model=list[FeedOut])
def list_feeds(request: Request, db: Session = Depends(get_db), folder: str | None = None, kind: FeedKind | None = None) -> list[FeedOut]:
    return _feeds_in(db, _uid(request, db), folder, kind)


def _feeds_in(db: Session, uid: int, folder: str | None, kind: FeedKind | None = None) -> list[FeedOut]:
    conditions = [READER_FEEDS, Feed.external_id != SEEDED]
    if folder is not None:
        conditions.append(FeedSubscription.folder == folder)
    if kind is not None:
        conditions.append(Feed.kind == kind)
    unread_counts = _unread_counts(db, uid)
    # sort_order first so the sidebar reflects what the user dragged; title
    # breaks ties, which is what every feed added before ordering existed has.
    rows = db.execute(
        select(Feed, FeedSubscription).join(FeedSubscription, tenancy.sub_join(uid)).where(*conditions)
        .order_by(FeedSubscription.folder, FeedSubscription.sort_order, Feed.title)
    ).all()
    return [_feed_out(f, s, unread_counts.get(f.id, 0)) for f, s in rows]


@router.get("/feeds/{feed_id}", response_model=FeedOut)
def get_feed(feed_id: int, request: Request, db: Session = Depends(get_db)) -> FeedOut:
    uid = _uid(request, db)
    feed, sub = _my_feed(db, uid, feed_id)
    if sub.folder == LEGACY_RADAR_FOLDER:
        raise HTTPException(404, "没有这个订阅")
    return _feed_out(feed, sub, _unread_counts(db, uid, feed_id).get(feed_id, 0))


# Community sources exist to be mined, so they arrive with scanning already on;
# an RSS feed of release notes does not.
_PAIN_BY_DEFAULT = {
    FeedKind.reddit, FeedKind.push, FeedKind.social_search,
    FeedKind.x_search, FeedKind.xhs_search, FeedKind.v2ex, FeedKind.epwk,
}


def _pain_by_default(kind: FeedKind, external_id: str) -> bool:
    # HN front page is news; an HN keyword search is the radar looking for asks.
    if kind is FeedKind.hackernews:
        return external_id.strip().startswith(("search:", "ask:"))
    return kind in _PAIN_BY_DEFAULT


class DiscoverFeedIn(BaseModel):
    url: str = Field(min_length=1, max_length=2000)


class DiscoveredFeed(BaseModel):
    kind: FeedKind
    external_id: str
    title: str
    site_url: str


class DiscoverFeedOut(BaseModel):
    candidates: list[DiscoveredFeed]
    message: str


@router.post("/feeds/discover", response_model=DiscoverFeedOut, summary="从网站发现 RSS 或 Atom 渠道")
def discover_feed(payload: DiscoverFeedIn) -> dict:
    from ..services.webpages.discovery import discover
    try:
        return discover(payload.url)
    except PageFetchError as exc:
        raise HTTPException(422, str(exc)) from exc


class PreviewItem(BaseModel):
    title: str
    url: str | None = None
    published_at: str | None = None


class PreviewCandidate(DiscoveredFeed):
    icon: str | None = None
    items: list[PreviewItem] = []
    subscribed: bool = False


class PreviewOut(BaseModel):
    candidates: list[PreviewCandidate]
    message: str


@router.post("/feeds/preview", response_model=PreviewOut, summary="识别网址里的订阅源，并预览最近几条")
def preview_feed(payload: DiscoverFeedIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """「添加订阅」对话框：粘网址 → 候选源（RSS / 网页 / GitHub 仓库）+ 每个最多 5 条最新内容。"""
    from ..services import feed_preview
    try:
        result = feed_preview.preview(payload.url)
    except PageFetchError as exc:
        raise HTTPException(422, str(exc)) from exc
    uid = _uid(request, db)
    for c in result["candidates"]:
        feed = db.scalar(select(Feed).where(Feed.kind == FeedKind(c["kind"]), Feed.external_id == c["external_id"]).limit(1))
        c["subscribed"] = feed is not None and tenancy.get_sub(db, uid, feed.id) is not None
    return result


class DesignChannelOption(BaseModel):
    id: str
    title: str
    site_url: str


@router.get("/channels/design-sites", response_model=list[DesignChannelOption])
def design_channel_options() -> list[DesignChannelOption]:
    from ..collectors.design import SITES
    return [DesignChannelOption(id=key, title=spec["title"], site_url=spec["site_url"]) for key, spec in SITES.items()]


def _twitter_handle(value: str) -> str:
    candidate = value.lstrip("@")
    try:
        url = urlsplit(value)
        if url.scheme in {"http", "https"} and url.hostname in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"} and not url.username:
            candidate = url.path.strip("/")
    except ValueError:
        pass
    if not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", candidate):
        raise HTTPException(422, "请输入 X 用户名（如 @example）或账号主页地址")
    return candidate.lower()


def _initial_feed_fetch(feed_id: int) -> None:
    from ..db import session_scope
    from ..worker import _collector_for
    from ..collectors.base import run_collector
    try:
        with session_scope() as db:
            feed = db.get(Feed, feed_id)
            if feed is not None and feed.is_active and feed.kind in {FeedKind.rss, FeedKind.website}:
                run_collector(db, _collector_for(feed.kind, runtime_settings.load(db)), feed)
    except Exception:
        logger.exception("initial collection failed feed=%s", feed_id)


@router.post("/feeds", response_model=FeedOut, status_code=201)
def add_feed(payload: FeedIn, background_tasks: BackgroundTasks, request: Request, db: Session = Depends(get_db)) -> FeedOut:
    """订一个源。别人已经订过的同一个源直接共用（只抓一次），没有才新建。"""
    uid = _uid(request, db)
    external_id = payload.external_id.strip()
    if not external_id:
        raise HTTPException(422, "请输入渠道地址或标识")
    folder = (payload.folder or "").strip() or None
    if payload.kind in {FeedKind.rss, FeedKind.website}:
        try:
            external_id = validate_url(external_id, resolve=False)
        except PageFetchError as exc:
            raise HTTPException(422, str(exc)) from exc
    identifier = Feed.external_id
    if payload.kind is FeedKind.twitter:
        external_id = _twitter_handle(external_id)
        identifier = func.lower(func.ltrim(func.trim(Feed.external_id), "@"))
    design_spec = None
    if payload.kind is FeedKind.design:
        from ..collectors.design import SITES
        external_id = external_id.lower()
        if external_id not in SITES:
            try:
                url = urlsplit(external_id)
                if url.scheme in {"http", "https"} and url.hostname and not url.username:
                    host = url.hostname.removeprefix("www.")
                    external_id = next(
                        (key for key, spec in SITES.items() if urlsplit(spec["site_url"]).netloc.removeprefix("www.") == host),
                        external_id,
                    )
            except ValueError:
                pass
        design_spec = SITES.get(external_id)
        if design_spec is None:
            raise HTTPException(422, f"审美站点只支持：{', '.join(SITES)}")
    billing.check_can_add_feed(db, uid, payload.kind)
    existing = select(Feed).where(Feed.kind == payload.kind, identifier == external_id).limit(1)
    if payload.module_id is not None and db.scalar(
        select(ChannelModule.id).where(ChannelModule.id == payload.module_id, ChannelModule.owner_id == uid)
    ) is None:
        raise HTTPException(404, "没有这个模块")
    privileged = billing.is_creator(db, uid)
    if (payload.pain_scan or payload.ai_page_enabled) and not privileged:
        _require_privileged(db, uid)

    title = (payload.title or "").strip()
    # 自己起的名字记在订阅上，不改共享源的标题（别人看到的仍是源自己的名字）；主管理员的会镜像到源上。
    feed = db.scalar(existing)
    created = feed is None
    if feed is not None and tenancy.get_sub(db, uid, feed.id) is not None:
        raise HTTPException(409, "这个渠道已经添加")
    if feed is None and payload.kind is FeedKind.rss:
        # 新源先抓一次：明显不是 RSS/Atom 的（网页、404）当场拒掉，别留一个永远报错的源。已有的源不再查。
        from ..services import feed_preview
        try:
            feed_preview.check_rss(external_id)
        except PageFetchError as exc:
            raise HTTPException(422, str(exc)) from exc
    if feed is None:
        feed = Feed(
            kind=payload.kind,
            external_id=external_id,
            title=external_id[:300],
            # 分组、模块记在订阅上；Feed 上的镜像列只跟主管理员（tenancy.mirror_to_feed）。
            is_active=payload.is_active,
        )
        if payload.kind is FeedKind.twitter:
            feed.site_url = f"https://x.com/{external_id}"
        if design_spec is not None:
            feed.site_url = design_spec["site_url"]
            feed.title = design_spec["title"]
        try:
            with db.begin_nested():
                db.add(feed)
                db.flush()
        except IntegrityError:
            # 另一个人刚好同时加了同一个源：用他的。
            feed = db.scalar(existing)
            created = False
            if feed is None:
                raise
    pain = _pain_by_default(payload.kind, external_id) if payload.pain_scan is None else payload.pain_scan
    ai_page = ai_pages.github_source(feed) if payload.ai_page_enabled is None else payload.ai_page_enabled
    sub = tenancy.subscribe(
        db, uid, feed, title=title or None, folder=folder,
        is_active=payload.is_active, pain_scan=bool(pain and privileged),
        ai_page_enabled=bool(ai_page and privileged), module_id=payload.module_id,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "这个渠道已经添加") from exc
    db.refresh(feed)
    if feed.is_active and feed.kind in {FeedKind.rss, FeedKind.website} and (created or feed.last_fetched_at is None):
        background_tasks.add_task(_initial_feed_fetch, feed.id)
    return _feed_out(feed, sub, _unread_counts(db, uid, feed.id).get(feed.id, 0))


@router.get("/design/assets/{key}.webp")
def design_asset(key: str) -> FileResponse:
    path = design_images.asset_path(key)
    if path is None or not path.is_file():
        raise HTTPException(404, "封面还未归档")
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/design/image")
def design_image(url: str = Query(min_length=8, max_length=2000)) -> FileResponse:
    return design_asset(design_images.key_for(url))


class FeedPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    # 空字符串 = 恢复默认图标；None = 不改。
    icon: str | None = Field(default=None, max_length=1000)
    folder: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None
    pain_scan: bool | None = None
    ai_page_enabled: bool | None = None
    ai_page_prompt: str | None = Field(default=None, max_length=3000)
    is_favorite: bool | None = None
    # 移进哪个模块；0 = 移出模块，None = 不改。
    module_id: int | None = Field(default=None, ge=0)


@router.patch("/feeds/{feed_id}", response_model=FeedOut)
def update_feed(feed_id: int, payload: FeedPatch, request: Request, db: Session = Depends(get_db)) -> FeedOut:
    uid = _uid(request, db)
    feed, sub = _my_feed(db, uid, feed_id)

    if payload.title is not None:
        # 改的是「我这里显示的名字」；清空 = 用源自己的标题。
        sub.title = payload.title.strip() or None
    if payload.icon is not None:
        icon = payload.icon.strip()
        # 只收两种：短的 emoji / 文字（≤ 8 个字符），或者 http(s) 图片地址。别的（javascript: 之类）一律不要。
        if icon and not (len(icon) <= 8 or re.match(r"https?://", icon)):
            raise HTTPException(400, "图标只能是一个 emoji，或者一张图片的 http(s) 地址")
        sub.icon = icon or None
    flags_changed = False
    if payload.is_active is not None:
        sub.is_active = payload.is_active
        if payload.is_active:
            # Re-enabling a feed the back-off switched off has to clear the
            # counter too, or the next single failure parks it again.
            feed.error_count = 0
            feed.last_error = None
            feed.is_active = True
        flags_changed = True
    if payload.pain_scan is not None:
        if payload.pain_scan:
            _require_privileged(db, uid)
        sub.pain_scan = payload.pain_scan
        flags_changed = True
    if payload.ai_page_enabled is not None:
        if payload.ai_page_enabled:
            _require_privileged(db, uid)
        sub.ai_page_enabled = payload.ai_page_enabled
        flags_changed = True
    if payload.ai_page_prompt is not None:
        sub.ai_page_prompt = payload.ai_page_prompt.strip() or None
    if payload.is_favorite is not None:
        sub.is_favorite = payload.is_favorite
    if payload.module_id is not None:
        if payload.module_id and db.scalar(
            select(ChannelModule.id).where(ChannelModule.id == payload.module_id, ChannelModule.owner_id == uid)
        ) is None:
            raise HTTPException(404, "没有这个模块")
        sub.module_id = payload.module_id or None
    if payload.folder is not None:
        target = payload.folder.strip() or None
        if target != sub.folder:
            if target:
                tenancy.ensure_folder(db, uid, target)
            sub.folder = target
            sub.sort_order = tenancy.next_order(db, uid, target)

    tenancy.mirror_to_feed(db, sub)
    if flags_changed:
        tenancy.sync_feed_flags(db, feed.id)
    db.commit()
    db.refresh(feed)
    db.refresh(sub)
    return _feed_out(feed, sub, _unread_counts(db, uid, feed.id).get(feed.id, 0))


class FeedOrderPayload(BaseModel):
    """The feeds of one group, in the order the user just dropped them into."""

    folder: str | None = None
    feed_ids: list[int]


@router.post("/feeds/reorder")
def reorder_feeds(payload: FeedOrderPayload, request: Request, db: Session = Depends(get_db)) -> dict[str, int]:
    uid = _uid(request, db)
    target = (payload.folder or "").strip() or None
    if target:
        tenancy.ensure_folder(db, uid, target)

    moved = 0
    for position, feed_id in enumerate(payload.feed_ids):
        sub = tenancy.get_sub(db, uid, feed_id)
        if sub is None:
            continue
        sub.folder = target
        sub.sort_order = position
        tenancy.mirror_to_feed(db, sub)
        moved += 1
    db.commit()
    return {"moved": moved}


@router.delete("/feeds/{feed_id}", status_code=204)
def delete_feed(feed_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    """取消订阅。没有别人订这个源了，源和它的文章一起删掉。"""
    uid = _uid(request, db)
    _, sub = _my_feed(db, uid, feed_id)
    tenancy.unsubscribe(db, sub)
    db.commit()
    return Response(status_code=204)


# -- push ingestion ----------------------------------------------------------
# Sources that need a logged-in browser (小红书、抖音、闲鱼、X 搜索) cannot be
# fetched from the server, so their collectors run on the desktop and send
# drafts here. The drafts go through the same upsert as every pulled source,
# so dedupe and pain scoring behave identically.


class PushItem(BaseModel):
    external_id: str = Field(min_length=1, max_length=500)
    title: str = Field(default="", max_length=600)
    url: str | None = Field(default=None, max_length=2000)
    author: str | None = Field(default=None, max_length=300)
    content_text: str | None = None
    content_html: str | None = None
    published_at: datetime | None = None


class PushPayload(BaseModel):
    entries: list[PushItem] = Field(default_factory=list, max_length=500)
    # A collector that hit a login wall or captcha reports it instead of
    # pushing nothing silently; it lands in the feed's error box in the UI.
    error: str | None = Field(default=None, max_length=2000)


@router.post("/feeds/{feed_id}/entries")
def push_entries(
    feed_id: int,
    body: PushPayload,
    request: Request,
    db: Session = Depends(get_db),
    x_push_token: str | None = Header(default=None),
) -> dict[str, int]:
    if not getattr(request.state, "integration_access_checked", False):
        if not settings.push_token:
            raise HTTPException(503, "push is disabled: INFOHUB_PUSH_TOKEN is not set")
        if not x_push_token or not secrets.compare_digest(x_push_token, settings.push_token):
            raise HTTPException(401, "bad push token")
    feed = db.get(Feed, feed_id)
    if feed is None:
        raise HTTPException(404, "feed not found")
    if feed.kind is not FeedKind.push:
        raise HTTPException(409, "only feeds of kind 'push' accept pushed entries")

    now = datetime.now(timezone.utc)
    drafts = [
        EntryDraft(
            external_id=i.external_id,
            title=i.title,
            url=i.url,
            author=i.author,
            content_text=i.content_text,
            content_html=i.content_html,
            published_at=i.published_at or now,
        )
        for i in body.entries
    ]
    added = upsert_entries(db, feed, drafts)
    feed.last_fetched_at = now
    feed.last_error = body.error or None
    feed.error_count = 0
    db.commit()
    return {"received": len(drafts), "added": added}


@router.get("/feeds/{feed_id}/rss.xml")
def feed_as_rss(feed_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    """Expose any feed -- including Telegram -- as standard RSS.

    Lets other readers subscribe to sources that have no feed of their own.
    """
    feed, _ = _my_feed(db, _uid(request, db), feed_id)

    entries = db.execute(
        select(Entry).where(Entry.feed_id == feed_id).order_by(Entry.published_at.desc()).limit(100)
    ).scalars()

    items = []
    for e in entries:
        link = e.url or f"urn:infohub:{feed.kind.value}:{feed.id}:{e.external_id}"
        items.append(
            "<item>"
            f"<title>{escape(e.title or '(untitled)')}</title>"
            f"<link>{escape(link)}</link>"
            f"<guid isPermaLink=\"false\">{escape(str(e.external_id))}</guid>"
            f"<pubDate>{format_datetime(e.published_at)}</pubDate>"
            f"<description>{escape(e.content_html or e.content_text or '')}</description>"
            "</item>"
        )

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel>'
        f"<title>{escape(feed.title)}</title>"
        f"<link>{escape(feed.site_url or 'https://github.com/')}</link>"
        f"<description>{escape(f'InfoHub feed: {feed.kind.value}')}</description>"
        + "".join(items)
        + "</channel></rss>"
    )
    return Response(content=xml, media_type="application/rss+xml")


# --------------------------------------------------------------------- entries
class EntryFilters(BaseModel):
    feed_id: int | None = None
    folder: str | None = None
    folder_id: int | None = Field(default=None, ge=1)
    kind: FeedKind | None = None
    module_id: int | None = Field(default=None, ge=1)
    unread_only: bool = False
    starred_only: bool = False
    pain_only: bool = False
    pain_min: int | None = Field(default=None, ge=0, le=100)
    search: str | None = None


def _entry_conditions(filters: EntryFilters, uid: int) -> list:
    """One scope for listing, counts and bulk actions, independent of pagination.

    用之前 select 要经过 _entry_select（join 我的订阅、outerjoin 我的条目状态）。
    """
    conditions = [READER_FEEDS]
    if filters.feed_id is not None:
        conditions.append(Entry.feed_id == filters.feed_id)
    if filters.folder_id is not None:
        conditions.append(FeedSubscription.folder == select(Folder.name).where(
            Folder.id == filters.folder_id, Folder.owner_id == uid).scalar_subquery())
    if filters.folder is not None:
        conditions.append(FeedSubscription.folder == filters.folder)
    if filters.kind is not None:
        conditions.append(Feed.kind == filters.kind)
    if filters.module_id is not None:
        conditions.append(FeedSubscription.module_id == filters.module_id)
    if filters.unread_only:
        conditions.append(tenancy.unread())
    if filters.starred_only:
        conditions.append(tenancy.starred())
    if filters.pain_only or filters.pain_min is not None:
        threshold = filters.pain_min if filters.pain_min is not None else 1
        conditions.append(Entry.pain_score >= threshold)
    if filters.search and filters.search.strip():
        # Treat typed % and _ literally, rather than as SQL wildcard operators.
        value = filters.search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{value}%"
        conditions.append(or_(*(column.ilike(pattern, escape="\\") for column in (
            Entry.title, Entry.title_translated, Entry.content_text, Entry.page_content_text, Entry.translation,
        ))))
    return conditions


def _entry_select(uid: int, *columns):
    """条目查询的骨架：只有我订了的源，带上我对每条的状态（没有就是 NULL）。"""
    return (
        select(*columns).select_from(Entry)
        .join(Feed, Feed.id == Entry.feed_id)
        .join(FeedSubscription, tenancy.sub_join(uid))
        .outerjoin(EntryState, tenancy.state_join(uid))
    )


def _my_entry(db: Session, uid: int, entry_id: int, *, lock: bool = False) -> tuple[Entry, Feed, FeedSubscription, EntryState | None]:
    """按 id 取一条，必须是我订了的源里的；不然 404（不暴露别人订了什么）。"""
    row = db.execute(
        _entry_select(uid, Entry.id).where(Entry.id == entry_id)
    ).first()
    if row is None:
        raise HTTPException(404, "no such entry")
    stmt = select(Entry).where(Entry.id == entry_id)
    entry = db.scalar(stmt.with_for_update() if lock else stmt)
    feed = db.get(Feed, entry.feed_id)
    sub = tenancy.get_sub(db, uid, feed.id)
    return entry, feed, sub, tenancy.state_of(db, uid, entry_id)


def _list_entries(
    db: Session, uid: int, filters: EntryFilters, limit: int = 50, before: datetime | None = None,
    before_score: int | None = None, before_id: int | None = None,
) -> list[EntryOut]:
    stmt = _entry_select(uid, Entry, Feed, FeedSubscription, EntryState).where(*_entry_conditions(filters, uid))
    if before:
        older = Entry.published_at < before
        if before_id is not None:
            older = or_(older, and_(Entry.published_at == before, Entry.id < before_id))
        if filters.pain_only and before_score is not None:
            # A lower score belongs on the next page even when its date is newer.
            stmt = stmt.where(or_(Entry.pain_score < before_score, and_(Entry.pain_score == before_score, older)))
        else:
            stmt = stmt.where(older)
    if filters.pain_only:
        stmt = stmt.order_by(Entry.pain_score.desc(), Entry.published_at.desc(), Entry.id.desc())
    else:
        stmt = stmt.order_by(Entry.published_at.desc(), Entry.id.desc())
    return [_entry_out(e, f, st, sb) for e, f, sb, st in db.execute(stmt.limit(limit)).all()]


@router.get("/entries", response_model=list[EntryOut])
def list_entries(
    request: Request,
    db: Session = Depends(get_db),
    filters: EntryFilters = Depends(),
    limit: int = Query(default=50, ge=1, le=200),
    before: datetime | None = None,
    before_score: int | None = Query(default=None, ge=0, le=100),
    before_id: int | None = Query(default=None, ge=1),
) -> list[EntryOut]:
    return _list_entries(db, _uid(request, db), filters, limit, before, before_score, before_id)


@router.get("/feeds/{feed_id}/entries", response_model=list[EntryOut])
def feed_entries(
    feed_id: int,
    request: Request,
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
    before: datetime | None = None,
    before_id: int | None = Query(default=None, ge=1),
) -> list[EntryOut]:
    uid = _uid(request, db)
    _, sub = _my_feed(db, uid, feed_id)
    if sub.folder == LEGACY_RADAR_FOLDER:
        raise HTTPException(404, "没有这个订阅")
    return _list_entries(db, uid, EntryFilters(feed_id=feed_id), limit, before, None, before_id)


@router.get("/entries/stats")
def entry_stats(request: Request, filters: EntryFilters = Depends(), db: Session = Depends(get_db)) -> dict[str, int]:
    uid = _uid(request, db)
    total, unread = db.execute(
        _entry_select(uid, func.count(Entry.id), func.count(Entry.id).filter(tenancy.unread()))
        .where(*_entry_conditions(filters, uid))
    ).one()
    return {"total": total, "unread": unread}


@router.get("/entries/{entry_id}", response_model=EntryOut)
def read_entry(entry_id: int, request: Request, db: Session = Depends(get_db)) -> EntryOut:
    """One entry by id. What the daily report links back into.

    A report item names an entry the digest is about, and following that link
    must work even when the entry is nowhere in the currently loaded page.
    """
    entry, feed, sub, state = _my_entry(db, _uid(request, db), entry_id)
    return _entry_out(entry, feed, state, sub)


class MarkPayload(BaseModel):
    is_read: bool | None = None
    is_starred: bool | None = None


@router.patch("/entries/{entry_id}", response_model=EntryOut)
def update_entry(entry_id: int, payload: MarkPayload, request: Request, db: Session = Depends(get_db)) -> EntryOut:
    uid = _uid(request, db)
    entry, feed, sub, state = _my_entry(db, uid, entry_id)
    was_starred = bool(state.is_starred) if state is not None else False
    values = {}
    if payload.is_read is not None:
        values["is_read"] = payload.is_read
    if payload.is_starred is not None:
        values["is_starred"] = payload.is_starred
    tenancy.upsert_states(db, uid, [entry.id], **values)
    created_task: CreateTask | None = None
    # 收藏的副作用（排成片、触发管线）只对管理员：成员收藏不能启动管理员的视频线。
    if payload.is_starred and not was_starred and _is_admin(request):
        # Starring is how an entry becomes CreateHub source material: the
        # enqueue happens on the False -> True edge only, so re-starring,
        # unstarring and restarring never duplicate queue rows. A failed task
        # is re-queued in place by the service.
        # 这条连线可以在设置里断开（createhub_material_on_star）：自动挑选打开之后，
        # 收藏可能只是个标记，不该每颗星都烧一条片子。
        # 「素材视频」这条线的总开关（流程图上那一行）关着时也不排。
        conf = runtime_settings.load(db)
        if conf.get("createhub_line_material", True) and conf.get("createhub_material_on_star", True):
            created_task, _ = createhub.enqueue_material(db, entry, origin="star")
        # 视频管线（2026-10-05）：有「收藏一篇」触发的管线各记一条 pending 运行，worker 一分钟内跑。
        # 所以收藏的响应里 create_task 是空的——任务要等那一分钟。管线出什么错都不能让收藏本身失败。
        _record_flow_event(db, "star", {"entry_id": entry.id})
    db.commit()
    db.expire_all()
    out = _entry_out(entry, feed, tenancy.state_of(db, uid, entry.id), sub)
    if created_task is not None:
        out.create_task = {"id": created_task.id, "status": created_task.status.value}
    return out


class MarkAllPayload(EntryFilters):
    before: datetime | None = None


class MarkReadPayload(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    read: bool = True


@router.post("/entries/mark-read")
def mark_read(payload: MarkReadPayload, request: Request, db: Session = Depends(get_db)) -> dict[str, int]:
    """Only update explicitly selected IDs (and only ones in my subscriptions)."""
    uid = _uid(request, db)
    mine = db.execute(
        select(Entry.id).where(Entry.id.in_(payload.ids), Entry.feed_id.in_(tenancy.my_feed_ids(uid)))
    ).scalars().all()
    updated = tenancy.upsert_states(db, uid, mine, is_read=payload.read)
    db.commit()
    return {"updated": updated}


@router.post("/entries/mark-all-read")
def mark_all_read(payload: MarkAllPayload, request: Request, db: Session = Depends(get_db)) -> dict[str, int]:
    uid = _uid(request, db)
    matching = _entry_select(uid, Entry.id).where(*_entry_conditions(payload, uid), tenancy.unread())
    if payload.before is not None:
        matching = matching.where(Entry.published_at < payload.before)
    updated = tenancy.mark_read_where(db, uid, matching)
    db.commit()
    return {"updated": updated}


# ------------------------------------------------------------------ enrichment
@router.post("/entries/{entry_id}/fetch-content", response_model=EntryOut)
def fetch_entry_content(entry_id: int, background_tasks: BackgroundTasks, request: Request, force: bool = False, db: Session = Depends(get_db)) -> EntryOut:
    entry, feed, sub, state = _my_entry(db, _uid(request, db), entry_id, lock=True)
    if not runtime_settings.load(db).get("webpage_fetch_enabled", True):
        raise HTTPException(409, "网页正文抓取已在设置中关闭")
    try:
        enqueue_page(db, entry, force=force)
    except PageFetchError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    if feed.kind == FeedKind.github_trending and entry.page_status == 'pending':
        from ..services.webpages.github import process_one as fetch_github
        background_tasks.add_task(fetch_github, entry_id)
    return _entry_out(entry, feed, state, sub)


class AIPageIn(BaseModel):
    prompt: str | None = Field(default=None, max_length=6000)


@router.post("/entries/{entry_id}/ai-page", response_model=EntryOut, status_code=202)
def generate_ai_page(entry_id: int, background_tasks: BackgroundTasks, request: Request, force: bool = False,
                     payload: AIPageIn | None = None,
                     db: Session = Depends(get_db)) -> EntryOut:
    uid = _uid(request, db)
    entry, feed, sub, state = _my_entry(db, uid, entry_id, lock=True)
    conf = runtime_settings.load(db)
    if not conf.get("ai_page_enabled"):
        raise HTTPException(503, "请在设置 → 内容处理 → AI 页面中启用 AI 页面版。")
    if not llm.available(conf, "ai_page_model", db):
        raise HTTPException(503, "页面转写的渠道或模型不可用，请在内容处理 → AI 页面中选择已启用的渠道和模型。")
    # AI 页面存在条目上、所有订阅者共用：已经有了就直接看，不算次数；重新生成和自定义提示词算一次。
    if force or entry.ai_page_status != "ready" or (payload is not None and payload.prompt is not None):
        billing.consume_ai(db, uid, "ai_page")
    if payload is not None and payload.prompt is not None:
        entry.ai_page_prompt = payload.prompt.strip() or None
    from ..services.webpages.github import needs_repair
    repair = feed.kind == FeedKind.github_trending and needs_repair(entry)
    if repair:
        enqueue_page(db, entry, force=True)
    ai_pages.enqueue(db, entry, feed, conf, force=force or repair)
    db.commit()
    if entry.ai_page_status == "pending":
        background_tasks.add_task(ai_pages.process_one, entry_id)
    return _entry_out(entry, feed, state, sub)


@router.post("/entries/{entry_id}/summarize")
def summarize_entry(entry_id: int, request: Request, db: Session = Depends(get_db)) -> dict[str, str]:
    uid = _uid(request, db)
    entry, *_ = _my_entry(db, uid, entry_id)
    if entry.summary:
        return {"summary": entry.summary}
    billing.consume_ai(db, uid, "summary")
    try:
        html, text = effective_content(entry)
        entry.summary = summarise(entry.title, article_text(text, html), conf=runtime_settings.load(db), owner_id=uid)
    except SummaryUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    db.commit()
    return {"summary": entry.summary}


@router.post("/entries/{entry_id}/translate")
def translate_entry(
    entry_id: int, request: Request, target: str | None = None, db: Session = Depends(get_db)
) -> dict:
    uid = _uid(request, db)
    entry, feed, _sub, _state = _my_entry(db, uid, entry_id)
    conf = runtime_settings.load(db)
    language = target or conf.get("translate_target_lang") or settings.translate_target_lang
    html, text = effective_content(entry)
    body = article_text(text, html, entry.title)
    # Legacy background translations were capped at 4000 characters. Rebuild
    # them on demand rather than returning a truncated cache forever.
    cached_chars = entry.translation_source_chars if entry.translation_source_chars is not None else 4000
    cache_valid = (
        entry.translation and cached_chars >= len(body)
        and entry.translation_target_lang == language
    )
    if not cache_valid:
        billing.consume_ai(db, uid, "translate")
    try:
        title = entry.title_translated
        want_title = should_translate_title(feed.kind, entry.title) and (
            not title or entry.translation_target_lang != language
        )
        if cache_valid:
            result = entry.translation
            if want_title:
                title = translate(entry.title, language, conf=conf, allow_ai_fallback=True)[:900]
        elif single_ai_call(conf):
            title_tr, result = translate_article(entry.title, body, language, conf, want_title=want_title)
            if want_title and title_tr:
                title = title_tr[:900]
        else:
            result = translate(body, language, conf=conf, allow_ai_fallback=True)
            if want_title:
                title = translate(entry.title, language, conf=conf, allow_ai_fallback=True)[:900]
        if feed.kind in _IDENTIFIER_KINDS and not title:
            title = identifier_gloss(entry.title, result)
    except TranslationUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    if not target:
        entry.translation = result
        entry.title_translated = title
        entry.translation_source_chars = len(body)
        entry.translation_target_lang = language
        entry.translated_at = datetime.now(timezone.utc)
        db.commit()
    return {"translation": result, "title_translated": title,
            "translation_is_partial": False, "translation_target_lang": language}


# --------------------------------------------------------------------- folders
class FolderOut(BaseModel):
    id: int
    name: str
    icon: str
    sort_order: int
    feed_count: int
    daily_digest_enabled: bool = False
    daily_digest_hour: int = 8


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    icon: str = Field(default="", max_length=16)
    daily_digest_enabled: bool = False
    daily_digest_hour: int = Field(default=8, ge=0, le=23)


def backfill_folders(db: Session) -> int:
    """Give every folder name that exists only on feeds a real row.

    The sidebar's groups used to be whatever distinct strings the feeds carried.
    Without this, an upgraded deployment would show its existing groups but let
    the user reorder none of them, because none of them exist as rows yet.
    多用户后：只补主管理员的（Feed.folder 是他那份订阅的镜像）；迁移前 owner_id 为空的也算他的。
    """
    admin = tenancy.primary_admin_id(db)
    known = set(db.execute(select(Folder.name).where(or_(Folder.owner_id.is_(None), Folder.owner_id == admin))).scalars())
    names = [
        n
        for n in db.execute(select(Feed.folder).where(Feed.folder.is_not(None)).distinct()).scalars()
        if n and n not in known
    ]
    for offset, name in enumerate(sorted(names)):
        db.add(Folder(owner_id=admin, name=name, sort_order=offset))
    return len(names)


def _folder_counts(db: Session, uid: int) -> dict[str, int]:
    return dict(
        db.execute(
            select(FeedSubscription.folder, func.count(FeedSubscription.id))
            .where(FeedSubscription.user_id == uid, FeedSubscription.folder.is_not(None))
            .group_by(FeedSubscription.folder)
        ).all()
    )


def _folder_out(folder: Folder, count: int) -> FolderOut:
    return FolderOut(
        id=folder.id,
        name=folder.name,
        icon=folder.icon,
        sort_order=folder.sort_order,
        feed_count=count,
        daily_digest_enabled=bool(getattr(folder, "daily_digest_enabled", False)),
        daily_digest_hour=int(getattr(folder, "daily_digest_hour", 8) if getattr(folder, "daily_digest_hour", None) is not None else 8),
    )


@router.get("/folders", response_model=list[FolderOut])
def list_folders(request: Request, db: Session = Depends(get_db)) -> list[FolderOut]:
    uid = _uid(request, db)
    counts = _folder_counts(db, uid)
    folders = db.execute(
        select(Folder).where(Folder.owner_id == uid, Folder.name != LEGACY_RADAR_FOLDER)
        .order_by(Folder.sort_order, Folder.id)
    ).scalars()
    return [_folder_out(f, counts.get(f.name, 0)) for f in folders]


def _my_folder(db: Session, uid: int, folder_id: int, *, reader: bool = True) -> Folder:
    folder = db.get(Folder, folder_id)
    if folder is None or folder.owner_id != uid or (reader and folder.name == LEGACY_RADAR_FOLDER):
        raise HTTPException(404, "没有这个分组")
    return folder


@router.get("/folders/{folder_id}", response_model=FolderOut)
def get_folder(folder_id: int, request: Request, db: Session = Depends(get_db)) -> FolderOut:
    uid = _uid(request, db)
    folder = _my_folder(db, uid, folder_id)
    return _folder_out(folder, _folder_counts(db, uid).get(folder.name, 0))


@router.get("/folders/{folder_id}/feeds", response_model=list[FeedOut])
def folder_feeds(folder_id: int, request: Request, db: Session = Depends(get_db)) -> list[FeedOut]:
    uid = _uid(request, db)
    return _feeds_in(db, uid, _my_folder(db, uid, folder_id).name)


@router.get("/folders/{folder_id}/entries", response_model=list[EntryOut])
def folder_entries(
    folder_id: int,
    request: Request,
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
    before: datetime | None = None,
    before_id: int | None = Query(default=None, ge=1),
) -> list[EntryOut]:
    uid = _uid(request, db)
    folder = _my_folder(db, uid, folder_id)
    return _list_entries(db, uid, EntryFilters(folder=folder.name), limit, before, None, before_id)


@router.post("/folders", response_model=FolderOut, status_code=201)
def add_folder(payload: FolderIn, request: Request, db: Session = Depends(get_db)) -> FolderOut:
    uid = _uid(request, db)
    name = payload.name.strip()
    if db.scalar(select(Folder.id).where(Folder.owner_id == uid, Folder.name == name)) is not None:
        raise HTTPException(409, "已经有同名分组了")
    last = db.scalar(select(func.max(Folder.sort_order)).where(Folder.owner_id == uid))
    folder = Folder(
        owner_id=uid,
        name=name,
        icon=payload.icon.strip(),
        sort_order=(last or 0) + 1,
        daily_digest_enabled=payload.daily_digest_enabled,
        daily_digest_hour=payload.daily_digest_hour,
    )
    db.add(folder)
    db.commit()
    db.refresh(folder)
    return _folder_out(folder, 0)


class FolderPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    icon: str | None = Field(default=None, max_length=16)
    daily_digest_enabled: bool | None = None
    daily_digest_hour: int | None = Field(default=None, ge=0, le=23)


def _mirror_folder_rename(db: Session, uid: int, old: str | None, new: str | None) -> None:
    """主管理员的分组改名 / 删除，Feed 上的镜像列跟着改（只动他订了的源）。"""
    if uid != tenancy.primary_admin_id(db):
        return
    mine = select(FeedSubscription.feed_id).where(FeedSubscription.user_id == uid)
    db.execute(update(Feed).where(Feed.id.in_(mine), Feed.folder == old).values(folder=new))


@router.patch("/folders/{folder_id}", response_model=FolderOut)
def update_folder(folder_id: int, payload: FolderPatch, request: Request, db: Session = Depends(get_db)) -> FolderOut:
    uid = _uid(request, db)
    folder = _my_folder(db, uid, folder_id, reader=False)

    if payload.icon is not None:
        folder.icon = payload.icon.strip()
    if payload.daily_digest_enabled is not None:
        folder.daily_digest_enabled = payload.daily_digest_enabled
    if payload.daily_digest_hour is not None:
        folder.daily_digest_hour = payload.daily_digest_hour

    if payload.name is not None:
        new_name = payload.name.strip()
        if new_name and new_name != folder.name:
            clash = db.scalar(select(Folder.id).where(
                Folder.owner_id == uid, Folder.name == new_name, Folder.id != folder_id))
            if clash:
                raise HTTPException(409, "已经有同名分组了")
            # Subscriptions hold the name, not the id, so a rename has to carry them
            # along or every feed in the group silently falls out of it. 只改我自己的订阅。
            db.execute(update(FeedSubscription).where(
                FeedSubscription.user_id == uid, FeedSubscription.folder == folder.name).values(folder=new_name))
            _mirror_folder_rename(db, uid, folder.name, new_name)
            folder.name = new_name

    db.commit()
    db.refresh(folder)
    return _folder_out(folder, _folder_counts(db, uid).get(folder.name, 0))


@router.delete("/folders/{folder_id}", status_code=204)
def delete_folder(
    folder_id: int,
    request: Request,
    delete_feeds: bool = False,
    db: Session = Depends(get_db),
) -> Response:
    """Remove a group. Its feeds move to ungrouped unless asked to go with it.

    Defaulting to keeping the feeds is the reversible choice: an accidental
    delete costs a drag back into a new group, not a re-subscription.
    「连源一起删」= 退订这些源（别人还订着的源不受影响）。
    """
    uid = _uid(request, db)
    folder = _my_folder(db, uid, folder_id, reader=False)

    if delete_feeds:
        for sub in list(db.execute(select(FeedSubscription).where(
                FeedSubscription.user_id == uid, FeedSubscription.folder == folder.name)).scalars()):
            tenancy.unsubscribe(db, sub)
    else:
        db.execute(update(FeedSubscription).where(
            FeedSubscription.user_id == uid, FeedSubscription.folder == folder.name).values(folder=None))
        _mirror_folder_rename(db, uid, folder.name, None)

    db.delete(folder)
    db.commit()
    return Response(status_code=204)


class FolderOrderPayload(BaseModel):
    folder_ids: list[int]


@router.post("/folders/reorder")
def reorder_folders(payload: FolderOrderPayload, request: Request, db: Session = Depends(get_db)) -> dict[str, int]:
    uid = _uid(request, db)
    moved = 0
    for position, folder_id in enumerate(payload.folder_ids):
        folder = db.get(Folder, folder_id)
        if folder is None or folder.owner_id != uid:
            continue
        folder.sort_order = position
        moved += 1
    db.commit()
    return {"moved": moved}


# --------------------------------------------------------------------- reports
class ReportOut(BaseModel):
    date: date
    status: ReportStatus
    headline: str | None
    entry_count: int
    model: str | None
    error: str | None
    generated_at: datetime | None
    payload: dict | None = None
    # True when storing this result also queued (or re-queued) the day's
    # CreateHub video. Purely informational, for the UI's toast.
    create_task_created: bool | None = None


def _report_out(report: DailyReport, *, full: bool) -> ReportOut:
    payload = _loads(report.payload)
    return ReportOut(
        date=report.report_date,
        status=report.status,
        headline=(payload or {}).get("headline"),
        entry_count=report.entry_count,
        model=report.model,
        error=report.error,
        generated_at=report.generated_at,
        payload=payload if full else None,
    )


@router.get("/reports", response_model=list[ReportOut])
def list_reports(
    db: Session = Depends(get_db),
    limit: int = Query(default=60, ge=1, le=365),
) -> list[ReportOut]:
    rows = db.execute(
        select(DailyReport).order_by(DailyReport.report_date.desc()).limit(limit)
    ).scalars()
    return [_report_out(r, full=False) for r in rows]


def _report_or_404(db: Session, day: date) -> DailyReport:
    report = db.execute(
        select(DailyReport).where(DailyReport.report_date == day)
    ).scalar_one_or_none()
    if report is None:
        raise HTTPException(404, "这一天还没有日报")
    return report


@router.get("/reports/{day}", response_model=ReportOut)
def read_report(day: date, db: Session = Depends(get_db)) -> ReportOut:
    return _report_out(_report_or_404(db, day), full=True)


@router.post("/reports/{day}/generate", response_model=ReportOut, status_code=202)
def generate_report(day: date, db: Session = Depends(get_db)) -> ReportOut:
    """Queue a day for (re)generation.

    202, not 200: nothing has been generated when this returns. The API cannot
    run the agent -- it queues, and the host runner picks the row up within a
    couple of minutes. The UI polls.
    """
    conf = runtime_settings.load(db)
    # The runner's claim (/reports/jobs/next) checks this same switch, so with it
    # off a queued row is never handed out: the day just sits at "排队中" with
    # nothing on screen saying why -- 2026-09-11 to 09-13 waited days that way.
    # Refuse up front and name the switch instead.
    if not conf.get("report_enabled"):
        raise HTTPException(409, "日报已关闭：先在设置里打开「启用每日日报」，再点生成")
    tz = reports.get_tz(str(conf.get("report_timezone") or ""))
    if day > reports.today_in(tz):
        raise HTTPException(400, "不能给未来的日期生成日报")

    report = reports.ensure_report(db, day, force=True)
    report.entry_count = reports.entry_count_for(db, day, tz)
    db.commit()
    db.refresh(report)
    return _report_out(report, full=False)


@router.get("/reports/{day}/pdf")
def report_pdf_download(day: date, db: Session = Depends(get_db)) -> Response:
    report = _report_or_404(db, day)
    payload = _loads(report.payload)
    if report.status is not ReportStatus.ready or not payload:
        raise HTTPException(409, "这一天的日报还没生成好")

    try:
        pdf = report_pdf.render(payload, generated_at=report.generated_at, model=report.model)
    except report_pdf.PdfUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc

    # Both forms: an ASCII filename every client understands, plus the RFC 5987
    # one carrying the Chinese name. filename* must be percent-encoded ASCII --
    # headers are latin-1 on the wire, so raw UTF-8 here becomes mojibake in the
    # save dialog rather than an error anyone would notice.
    pretty = quote(f"InfoHub 日报 {day.isoformat()}.pdf")
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="infohub-daily-{day.isoformat()}.pdf"; '
                f"filename*=UTF-8''{pretty}"
            ),
        },
    )


# ------------------------------------------------- reports: the runner's side
# ------------------------------------------------------------------ createhub
# The video queue behind CreateHub. Same shape as the reports section on
# purpose: one public list/enqueue face for the UI, plus a claim/result pair
# that belongs to the host-side runner.
class CreateTaskOut(BaseModel):
    id: int
    kind: CreateTaskKind
    status: CreateTaskStatus
    # star / auto / report / manual；这一列加上之前排的任务是 null。
    origin: str | None
    slug: str
    title: str
    source: str | None
    url: str | None
    entry_id: int | None
    report_date: date | None
    video_path: str | None
    final_phase: str | None
    duration_seconds: int | None
    model: str | None
    error: str | None
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # 谁排的（users.id）；null = 管理员 / 自动排的。
    owner_id: int | None = None


def _task_out(task: CreateTask, *, member: bool = False) -> CreateTaskOut:
    return CreateTaskOut(
        id=task.id, kind=task.kind, status=task.status, origin=task.origin, slug=task.slug,
        title=task.title, source=task.source, url=task.url,
        entry_id=task.entry_id, report_date=task.report_date,
        # 成片在宿主机上的绝对路径不给成员看：他只需要 /video 这个下载地址。
        video_path=None if member else task.video_path, final_phase=task.final_phase,
        duration_seconds=task.duration_seconds, model=None if member else task.model, error=task.error,
        requested_at=task.requested_at, started_at=task.started_at,
        finished_at=task.finished_at, owner_id=task.owner_id,
    )


def _task_for(db: Session, request: Request, task_id: int) -> CreateTask:
    """按 id 取任务；成员只拿得到自己的，别人的一律当不存在（404，不泄露有没有这条）。"""
    task = db.get(CreateTask, task_id)
    p = principal_of(request)
    if not task or (not p.is_admin and task.owner_id != p.user_id):
        raise HTTPException(404, "没有这个任务")
    return task


def check_video_quota(db: Session, request: Request) -> None:
    """成员每天能排几条出片任务（北京时间）。管理员和 runner 不限。超了 429。"""
    p = principal_of(request)
    if p.is_admin or p.user_id is None:
        return
    user = db.execute(select(User).where(User.id == p.user_id).with_for_update()).scalar_one_or_none()
    quota = authsvc.video_quota(user) if user else 0
    used = authsvc.videos_today(db, p.user_id)
    if used >= quota:
        raise HTTPException(429, f"今天的出片额度用完了（{used}/{quota}），明天再来，或者找管理员调额度")


@router.get("/createhub/tasks", response_model=list[CreateTaskOut])
def list_create_tasks(
    request: Request,
    db: Session = Depends(get_db),
    kind: CreateTaskKind | None = None,
    status: CreateTaskStatus | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[CreateTaskOut]:
    p = principal_of(request)
    stmt = select(CreateTask).order_by(CreateTask.id.desc()).limit(limit)
    if not p.is_admin:
        stmt = stmt.where(CreateTask.owner_id == p.user_id)
    if kind is not None:
        stmt = stmt.where(CreateTask.kind == kind)
    if status is not None:
        stmt = stmt.where(CreateTask.status == status)
    return [_task_out(t, member=not p.is_admin) for t in db.execute(stmt).scalars()]


@router.get("/createhub/tasks/jobs/next")
def claim_create_job(
    db: Session = Depends(get_db),
    claim_timeout: int = Query(default=createhub.DEFAULT_CLAIM_TIMEOUT, ge=60),
    daily_limit: int | None = Query(default=None, ge=0),
    today: date | None = None,
) -> dict[str, object]:
    """Hand the host-side runner one video task to produce, or nothing.

    Declared before the parameterised task routes below (FastAPI matches in
    declaration order) so "jobs" is never read as a task id. `daily_limit` and
    `today` come from the runner, which owns the local calendar: capping
    happens at claim time so a capped daily stays pending instead of being
    claimed and then abandoned in `running`.
    """
    heartbeat.beat("create_runner", every=5)
    task = createhub.claim_next(
        db, claim_timeout=claim_timeout, daily_limit=daily_limit, today=today
    )
    db.commit()
    if task is None:
        return {"job": None}
    return {
        "job": {
            "id": task.id,
            "kind": task.kind.value,
            "slug": task.slug,
            "title": task.title,
            "source": task.source,
            "url": task.url,
            "extra": task.extra,
            "report_date": task.report_date.isoformat() if task.report_date else None,
            "entry_id": task.entry_id,
            "origin": task.origin,
            "owner_id": task.owner_id,
            "attempt": task.attempts,
            # 认领这一刻的设置快照：截不截网页、要不要自动上传、传哪几个平台。
            # 视频管线排的任务自带一份管线快照（task.options：发哪个号、写稿要求……），盖在上面。
            "options": createhub.options_for_task(
                user_preferences.effective(
                    db, runtime_settings.load(db, fresh=True), task.owner_id),
                task, member=desk.owned_by_member(db, task)
            ),
        }
    }


class RunnerBeat(BaseModel):
    task_id: int | None = None
    attempt: int | None = None

@router.post("/createhub/runner/heartbeat")
def runner_heartbeat(body: RunnerBeat, db: Session = Depends(get_db)) -> dict:
    heartbeat.beat("create_runner", every=5, task_id=body.task_id)
    if body.task_id is not None:
        task = db.get(CreateTask, body.task_id)
        if task is None or task.status is not CreateTaskStatus.running or body.attempt != task.attempts:
            raise HTTPException(409, "任务已不属于这次出片")
        task.lease_at = datetime.now(timezone.utc)
        db.commit()
    return {"ok": True}


class CreateTaskIn(BaseModel):
    """Manual enqueue: exactly one of the fields, matching the kind to queue."""

    entry_id: int | None = None
    report_date: date | None = None


@router.post("/createhub/tasks", status_code=201)
def enqueue_create_task(payload: CreateTaskIn, db: Session = Depends(get_db)) -> dict[str, object]:
    given = [payload.entry_id is not None, payload.report_date is not None]
    if sum(given) != 1:
        raise HTTPException(400, "entry_id、report_date 恰好给一个")

    if payload.entry_id is not None:
        entry = db.get(Entry, payload.entry_id)
        if not entry:
            raise HTTPException(404, "没有这条内容")
        task, created = createhub.enqueue_material(db, entry, origin="manual")
    else:
        assert payload.report_date is not None
        report = db.execute(
            select(DailyReport).where(DailyReport.report_date == payload.report_date)
        ).scalar_one_or_none()
        if report is None:
            raise HTTPException(404, "这一天还没有日报")
        if report.status is not ReportStatus.ready:
            raise HTTPException(409, "这一天的日报还没生成好，不能进视频队列")
        task, created = createhub.enqueue_daily(db, payload.report_date, origin="manual")

    db.commit()
    return {"task": _task_out(task).model_dump(mode="json"), "created": created}


@router.get("/createhub/tasks/{task_id}", response_model=CreateTaskOut)
def read_create_task(task_id: int, request: Request, db: Session = Depends(get_db)) -> CreateTaskOut:
    p = principal_of(request)
    return _task_out(_task_for(db, request, task_id), member=not p.is_admin)


@router.post("/createhub/tasks/{task_id}/retry", response_model=CreateTaskOut)
def retry_create_task(task_id: int, request: Request, db: Session = Depends(get_db)) -> CreateTaskOut:
    task = _task_for(db, request, task_id)
    if task.status is not CreateTaskStatus.failed:
        raise HTTPException(409, "只有失败的任务可以重试")
    # 重试也是再花一次钱，照样占当天额度（今天排的任务重试不重复算：requested_at 已经在今天）。
    if task.requested_at < authsvc.today_start_utc():
        check_video_quota(db, request)
    task.status = CreateTaskStatus.pending
    task.error = None
    task.requested_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(task)
    return _task_out(task, member=not principal_of(request).is_admin)


@router.delete("/createhub/tasks/{task_id}", status_code=204)
def cancel_create_task(task_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    """Remove a queued task. Running/ready tasks are left alone: the runner may
    be mid-flight on the former, and the latter holds the produced video."""
    task = _task_for(db, request, task_id)
    if task.status is not CreateTaskStatus.pending:
        raise HTTPException(409, "只在排队中的任务可以移除")
    db.delete(task)
    db.commit()
    return Response(status_code=204)


class CreateTaskResult(BaseModel):
    attempt: int | None = None
    video_path: str | None = None
    # 稿件台（M6）：出片适配器交回的口播全文和发布用的标题、简介、话题。
    script: str | None = None
    meta: dict | None = None
    final_phase: str | None = None
    duration_seconds: int | None = None
    model: str | None = None
    error: str | None = None


@router.post("/createhub/tasks/{task_id}/result", response_model=CreateTaskOut)
def submit_create_task_result(
    task_id: int, body: CreateTaskResult, db: Session = Depends(get_db)
) -> CreateTaskOut:
    task = db.get(CreateTask, task_id)
    if not task:
        raise HTTPException(404, "没有这个任务")

    if body.attempt is not None and body.attempt != task.attempts:
        raise HTTPException(409, '这是上一轮出片的结果，不能覆盖新任务')
    if task.status is not CreateTaskStatus.running:
        if task.status is CreateTaskStatus.ready and body.video_path == task.video_path:
            return _task_out(task)
        raise HTTPException(409, '任务当前不在出片中')
    task.lease_at = None

    if body.error or not body.video_path:
        task.status = CreateTaskStatus.failed
        task.error = (body.error or "runner 没有返回成片路径")[:4000]
    else:
        task.status = CreateTaskStatus.ready
        task.video_path = body.video_path[:500]
        task.final_phase = (body.final_phase or "FINALIZED")[:60]
        task.duration_seconds = body.duration_seconds
        task.model = (body.model or "")[:120] or None
        task.error = None
        task.finished_at = datetime.now(timezone.utc)
        # 进稿件台：待确认，或者（管线选了自动确认）直接通过、排进发布队列。
        desk.on_rendered(db, task, script=body.script, meta=body.meta)
    task.finished_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(task)
    return _task_out(task)


@router.get("/createhub/tasks/{task_id}/video")
def stream_create_video(task_id: int, request: Request, db: Session = Depends(get_db)) -> FileResponse:
    """Stream the produced mp4 from the store.

    The runner writes videos on the host under $INFOHUB_STORE/createhub/<slug>/;
    the API container mounts that directory read-only at /data/createhub. The
    slug comes from the task row, never from the request, and is validated
    again here -- no client-controlled string gets near the filesystem.
    """
    task = _task_for(db, request, task_id)
    if task.status is not CreateTaskStatus.ready or not task.video_path:
        raise HTTPException(409, "成片还没生成好")
    slug = task.slug
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise HTTPException(409, "任务 slug 不合法")
    from ..services.assets import video_path
    path = video_path(Path(settings.data_dir) / "createhub", slug, task.owner_id)
    if not path.is_file():
        raise HTTPException(503, "成片还没同步进服务容器（检查 compose 里的只读挂载）")
    return FileResponse(path, media_type="video/mp4")


# -------------------------------------------------------------------- settings
@router.get("/settings")
def read_settings(db: Session = Depends(get_db)) -> list[dict[str, object]]:
    return runtime_settings.describe(db)


@router.put("/settings")
def write_settings(payload: dict[str, object], db: Session = Depends(get_db)) -> list[dict[str, object]]:
    runtime_settings.save(db, payload)
    db.commit()
    return runtime_settings.describe(db)


@router.get("/config")
def client_config(db: Session = Depends(get_db)) -> dict[str, object]:
    """What the UI needs to know about which optional features are on."""
    conf = runtime_settings.load(db)
    has_key = llm.available(conf, "ai_model", db)
    pain_ok = llm.available(conf, "pain_model", db)
    return {
        "ai_enabled": bool(conf.get("ai_enabled") and has_key),
        "ai_page_enabled": bool(conf.get("ai_page_enabled") and llm.available(conf, "ai_page_model", db)),
        "ai_page_default_view": bool(conf.get("ai_page_default_view", True)),
        "translate_enabled": str(conf.get("translate_provider") or "none").lower() != "none",
        "webpage_fetch_enabled": bool(conf.get("webpage_fetch_enabled", True)),
        "translate_target_lang": conf.get("translate_target_lang"),
        "translate_ai_fallback": conf.get("translate_ai_fallback", True),
        "telegram_enabled": settings.telegram_enabled,
        "report_enabled": bool(conf.get("report_enabled")),
        "pain_enabled": bool(conf.get("pain_enabled") and pain_ok),
        "pain_min_score": int(conf.get("pain_min_score") or 0),
        # 需求雷达里要先配置才会抓的，侧栏加源时据此提示
        "x_search_enabled": bool(str(conf.get("x_search_auth_token") or "").strip()),
        # 小红书 / 国内平台搜索在 browser 容器里搜，要那个平台有一个登录好的号（搜索号 radar 优先）
        "search_platforms": _search_platforms(db),
    }


def _search_platforms(db: Session) -> dict[str, bool]:
    """每个平台有没有能拿来搜的号（有登录态、没被查出掉线）。B 站不登录也能搜。"""
    from ..models import SocialAccount

    ok = {a.platform for a in db.execute(select(SocialAccount)).scalars()
          if a.session_enc and a.logged_in is not False}
    return {p: (p in ok or p == "bilibili") for p in ("xiaohongshu", "douyin", "bilibili", "kuaishou")}


# ------------------------------------------------------------------ presets
@router.get("/presets")
def list_presets() -> list[dict[str, object]]:
    return presets.available()


@router.post("/presets/{name}")
def apply_preset(name: str, background_tasks: BackgroundTasks, request: Request, db: Session = Depends(get_db)) -> dict:
    """Add every feed of a preset that is not there yet; existing ones are untouched."""
    uid = _uid(request, db)
    try:
        result = presets.apply(db, name, uid, privileged=billing.is_creator(db, uid))
    except KeyError:
        raise HTTPException(404, "没有这个订阅包")
    db.commit()
    fresh = [fid for fid in result.pop("feed_ids", [])
             if (f := db.get(Feed, fid)) is not None and f.last_fetched_at is None]
    if fresh:
        # 刚订上就能看到内容，不用等下一轮采集。
        background_tasks.add_task(initial_fetch_many, fresh)
    return result


def initial_fetch_many(feed_ids: list[int], limit: int = 30) -> None:
    """订阅包、OPML 导入后：把还没抓过的源挨个抓一次（最多 limit 个，剩下的等采集器）。"""
    for fid in feed_ids[:limit]:
        _initial_feed_fetch(fid)


# ------------------------------------------------------------------ autoselect
class AutoselectIn(BaseModel):
    report_date: date | None = None


@router.post("/createhub/autoselect")
def run_autoselect(payload: AutoselectIn, db: Session = Depends(get_db)) -> dict[str, object]:
    """按一份日报现在就自动挑一次选题（不给日期就用最新一份已生成的）。

    和日报生成后自动触发的是同一个函数，额度也按同一份日报算，所以点多少次都不会
    超过「每份日报自动挑几条」。这里不看「自动挑选」开关：人手动点了，就是要挑。
    """
    stmt = select(DailyReport).where(DailyReport.status == ReportStatus.ready)
    if payload.report_date is not None:
        stmt = stmt.where(DailyReport.report_date == payload.report_date)
    report = db.execute(stmt.order_by(DailyReport.report_date.desc()).limit(1)).scalar_one_or_none()
    if report is None or not report.payload:
        raise HTTPException(404, "没有已生成的日报可以挑")
    conf = runtime_settings.load(db, fresh=True)
    picked = createhub.autoselect_from_report(db, json.loads(report.payload), conf)
    db.commit()
    return {
        "report_date": report.report_date.isoformat(),
        "limit": int(conf.get("createhub_autoselect_per_day") or 0),
        "picked": [_task_out(t).model_dump(mode="json") for t in picked],
    }


# ---------------------------------------------------------------------- system
# 系统总览：服务器上各个模块现在怎么样、彼此怎么连。
#
# 容器看不见宿主机的 systemd 和 docker，所以状态由宿主机采集器
# （pipeline/system/collect.py，或 worker 里的 services/system_snapshot.py，每分钟一次）写成 JSON，放进
# createhub 目录下的 _status/（`_` 开头，不会和视频的 slug 撞）。这里只负责拼上
# 数据库里现成的数字和设置值。
SYSTEM_STATUS = Path(settings.data_dir) / "_status" / "system.json"
# 采集器每分钟写一次。三分钟没更新就说出来，别让页面装作是实时的。
SYSTEM_STALE_SECONDS = 180


def _system_live(db: Session, conf: dict) -> dict[str, list[str]]:
    """数据库里现成的数字，按模块 id 挂到总览页的卡片上。"""
    now = datetime.now(timezone.utc)
    tz = reports.get_tz(str(conf.get("report_timezone") or ""))
    local_midnight = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    live: dict[str, list[str]] = {}

    new_entries = db.scalar(
        select(func.count(Entry.id)).where(Entry.fetched_at >= now - timedelta(days=1))
    ) or 0
    feeds_on = db.scalar(select(func.count(Feed.id)).where(Feed.is_active.is_(True))) or 0
    feeds_bad = db.scalar(
        select(func.count(Feed.id)).where(Feed.is_active.is_(True), Feed.error_count > 0)
    ) or 0
    live["infohub-collect"] = [
        f"近 24 小时新增 {new_entries} 条",
        f"{feeds_on} 个源在抓" + (f"，{feeds_bad} 个在报错" if feeds_bad else ""),
    ]

    hour = int(conf.get("report_hour") or 8)
    report_lines = [f"每天 {hour:02d}:00 为前一天生成"]
    latest = db.execute(
        select(DailyReport).order_by(DailyReport.report_date.desc()).limit(1)
    ).scalar_one_or_none()
    if latest is not None:
        word = {"pending": "排队中", "running": "生成中", "ready": "已生成", "failed": "生成失败"}
        report_lines.append(
            f"最新一份 {latest.report_date.isoformat()}：{word.get(latest.status.value, latest.status.value)}"
        )
    live["daily-report"] = report_lines

    counts = dict(
        db.execute(
            select(CreateTask.status, func.count(CreateTask.id)).group_by(CreateTask.status)
        ).all()
    )

    def n(status: CreateTaskStatus) -> int:
        return int(counts.get(status, 0))

    queue_lines = [
        f"排队 {n(CreateTaskStatus.pending)} · 生成中 {n(CreateTaskStatus.running)} · "
        f"完成 {n(CreateTaskStatus.ready)} · 失败 {n(CreateTaskStatus.failed)}"
    ]
    running = db.execute(
        select(CreateTask)
        .where(CreateTask.status == CreateTaskStatus.running)
        .order_by(CreateTask.started_at)
        .limit(1)
    ).scalar_one_or_none()
    if running is not None:
        queue_lines.append(f"正在做：{running.title[:40]}")
    live["createhub-queue"] = queue_lines

    auto_today = db.scalar(
        select(func.count(CreateTask.id)).where(
            CreateTask.origin == "auto", CreateTask.requested_at >= local_midnight
        )
    ) or 0
    live["autoselect"] = [
        f"每份日报挑 {int(conf.get('createhub_autoselect_per_day') or 0)} 条 · 今天挑了 {auto_today} 条"
    ]

    done_today = db.scalar(
        select(func.count(CreateTask.id)).where(
            CreateTask.status == CreateTaskStatus.ready, CreateTask.finished_at >= local_midnight
        )
    ) or 0
    live["create-runner"] = [f"今天出片 {done_today} 条"]
    return live


@router.get("/system")
def system_overview(db: Session = Depends(get_db)) -> dict[str, object]:
    snapshot: dict[str, object] = {}
    problem: str | None = None
    try:
        snapshot = json.loads(SYSTEM_STATUS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        problem = "还没有状态文件：宿主机上的采集器（infohub-system-status.timer）没装，或者还没跑过。"
    except (OSError, ValueError) as exc:
        problem = f"状态文件读不了：{exc}"

    age: float | None = None
    generated = snapshot.get("generated_at")
    if isinstance(generated, str):
        try:
            stamp = datetime.fromisoformat(generated.replace("Z", "+00:00"))
            age = (datetime.now(timezone.utc) - stamp).total_seconds()
        except ValueError:
            age = None
    if problem is None and (age is None or age > SYSTEM_STALE_SECONDS):
        problem = f"状态文件已经 {int((age or 0) // 60)} 分钟没更新，采集器可能停了，下面显示的不是最新状态。"

    conf = runtime_settings.load(db, fresh=True)
    # 设置关着的模块直接显示「关着」，不管宿主机那边探测到什么：关掉的连线就是断开的。
    modules = []
    for module in snapshot.get("modules") or []:
        key = module.get("enabled_setting")
        if key and not conf.get(key):
            label = runtime_settings.BY_KEY[key].label if key in runtime_settings.BY_KEY else key
            module = {
                **module,
                "status": {**(module.get("status") or {}), "state": "off", "text": f"已关闭（设置里的「{label}」）"},
            }
        modules.append(module)

    # 视频管线在流程图上各占一行，插在「每日教程片」后面（没有就「手动出片」后面，再没有就放最后）。
    # 它们在数据库里，不在 modules.json，行首的开关就是管线的开关。
    # 有图的管线（2026-10-05 起，docs/flows.md「流程图」）每个节点一个方块（kind=flow），
    # 还没有图的老文件夹管线一行一个方块，和以前一样。
    lines = list(snapshot.get("lines") or [])
    edges = list(snapshot.get("edges") or [])
    map_ = dict(snapshot.get("map") or {})
    order = list(map_.get("lines") or [])
    pipe_lines = []
    try:
        f_lines, f_modules, f_edges = flows.system_lanes(db, {m.get("id") for m in modules})
        lines.extend(f_lines)
        modules.extend(f_modules)
        edges.extend(f_edges)
        pipe_lines.extend(line["id"] for line in f_lines)
    except Exception:  # noqa: BLE001 -- 管线读不出来不能拖垮整张总览
        logger.exception("could not render flow pipelines for /api/system")
    try:
        pipes = pipelines.list_pipelines(db)
    except Exception:  # noqa: BLE001 -- 管线读不出来不能拖垮整张总览
        logger.exception("could not list pipelines for /api/system")
        pipes = []
    for p in pipes:
        lid = f"pipe-{p['id']}"
        prog = p.get("progress") or {}
        if p.get("problem"):
            state, text = "warn", p["problem"]
        elif not p["enabled"]:
            state, text = "off", "管线关着"
        else:
            state, text = "ok", f"已做 {prog.get('done', 0)}/{prog.get('total', 0)}，今天排了 {prog.get('today', 0)} 条"
        lines.append({
            "id": lid, "name": f"管线 · {p['name']}", "flow": True,
            "desc": f"从「{p['root_label']} / {p['path'] or '（根目录）'}」每天排 {p['per_day']} 条",
            "pipeline": {"id": p["id"], "enabled": p["enabled"]},
        })
        modules.append({
            "id": lid, "line": lid, "name": p["name"], "kind": "api",
            "desc": f"视频管线：「{p['root_label']} / {p['path']}」里每个子文件夹或每篇文字算一条，"
                    f"到日报的钟点后每天按顺序排 {p['per_day']} 条，走 beatreel。在工作台「视频管线」里改。",
            "status": {"state": state, "text": text},
            "pipeline_id": p["id"],
        })
        edges.append({"from": lid, "to": "createhub-queue", "label": f"每天 {p['per_day']} 条"})
        pipe_lines.append(lid)
    if pipe_lines and order:
        anchor = next((a for a in ("v-tutorial", "v-manual") if a in order), None)
        at = order.index(anchor) + 1 if anchor else len(order)
        map_["lines"] = order[:at] + pipe_lines + order[at:]

    return {
        **snapshot,
        "lines": lines,
        "edges": edges,
        "map": map_,
        "modules": modules,
        "age_seconds": age,
        "problem": problem,
        "live": _system_live(db, conf),
        # 连线开关要知道当前值。密钥一律不回传。
        "settings": {f.key: conf[f.key] for f in runtime_settings.EDITABLE if f.kind != "secret"},
    }


# ------------------------------------------------------------------------ home
# 首页：一屏看完今天进了多少、处理了多少、哪些渠道能用、雷达挑出了什么。
# 全是数据库里现成的列，不新增任何采集。「今天」按日报时区的零点算，和日报口径一致。
SEEDED = "__seeded__"


def _entry_brief(entry: Entry, feed: Feed, sub: FeedSubscription | None = None, state: EntryState | None = None) -> dict[str, object]:
    return {
        "id": entry.id,
        "feed_id": feed.id,
        "feed_title": (sub.title if sub is not None and sub.title else feed.title),
        "feed_kind": feed.kind.value,
        "title": entry.title,
        "title_translated": entry.title_translated,
        "url": entry.url,
        "published_at": entry.published_at.isoformat() if entry.published_at else None,
        "is_read": bool(state.is_read) if state is not None else False,
        "is_starred": bool(state.is_starred) if state is not None else False,
    }


@router.get("/home")
def home_overview(request: Request, db: Session = Depends(get_db)) -> dict[str, object]:
    uid = _uid(request, db)
    admin = _is_admin(request)
    conf = runtime_settings.load(db)
    now = datetime.now(timezone.utc)
    tz = reports.get_tz(str(conf.get("report_timezone") or ""))
    midnight = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    day_ago = now - timedelta(days=1)
    pain_min = max(int(conf.get("pain_min_score") or 0), 1)
    real_feed = and_(Feed.external_id != SEEDED, READER_FEEDS)

    def count(*where) -> int:
        stmt = _entry_select(uid, func.count(Entry.id)).where(real_feed, *where)
        return int(db.scalar(stmt) or 0)

    entries = {
        "today": count(Entry.fetched_at >= midnight),
        "last_24h": count(Entry.fetched_at >= day_ago),
        "translated_today": count(Entry.translated_at >= midnight, Entry.title_translated.is_not(None)),
        "pain_scored_today": count(Entry.pain_at >= midnight),
        "pain_hits_today": count(Entry.pain_at >= midnight, Entry.pain_score >= pain_min),
        "unread": count(tenancy.unread()),
        "starred": count(tenancy.starred()),
    }

    # 24 小时节奏：每小时进来多少条，最后一格是当前这一小时。
    age_h = func.floor(
        (func.extract("epoch", func.now()) - func.extract("epoch", Entry.fetched_at)) / 3600
    ).label("h")
    hourly = [0] * 24
    for h, c in db.execute(
        select(age_h, func.count(Entry.id))
        .where(Entry.fetched_at >= day_ago, Entry.feed_id.in_(tenancy.my_feed_ids(uid))).group_by(age_h)
    ).all():
        if h is not None and 0 <= int(h) < 24:
            hourly[23 - int(h)] += int(c)

    # 渠道：可用 = 开着且最近一次没报错。
    feed_rows = []
    for f, sb in db.execute(
        select(Feed, FeedSubscription).join(FeedSubscription, tenancy.sub_join(uid)).where(real_feed)
    ).all():
        # 首页按「我这里」看：名字用我的、开关是我的订阅和源都开着。
        feed_rows.append(SimpleNamespace(
            id=f.id, kind=f.kind, title=sb.title or f.title, is_active=bool(f.is_active and sb.is_active),
            error_count=f.error_count, last_error=f.last_error,
        ))
    today_by_feed = {
        fid: int(c)
        for fid, c in db.execute(
            select(Entry.feed_id, func.count(Entry.id))
            .where(Entry.fetched_at >= midnight, Entry.feed_id.in_(tenancy.my_feed_ids(uid)))
            .group_by(Entry.feed_id)
        ).all()
    }
    kinds: dict[str, dict[str, int]] = {}
    for f in feed_rows:
        k = kinds.setdefault(f.kind.value, {"feeds": 0, "active": 0, "healthy": 0, "erroring": 0, "today": 0})
        k["feeds"] += 1
        k["today"] += today_by_feed.get(f.id, 0)
        if f.is_active:
            k["active"] += 1
            k["erroring" if f.error_count else "healthy"] += 1
    active = [f for f in feed_rows if f.is_active]
    feeds = {
        "total": len(feed_rows),
        "active": len(active),
        "healthy": sum(1 for f in active if not f.error_count),
        "erroring": sum(1 for f in active if f.error_count),
        "paused": len(feed_rows) - len(active),
        "silent_today": sum(1 for f in active if not today_by_feed.get(f.id)),
        "by_kind": [{"kind": k, **v} for k, v in sorted(kinds.items(), key=lambda kv: -kv[1]["today"])],
        "top_today": [
            {"id": f.id, "title": f.title, "kind": f.kind.value, "count": today_by_feed[f.id]}
            for f in sorted((f for f in feed_rows if today_by_feed.get(f.id)), key=lambda f: -today_by_feed[f.id])[:6]
        ],
        "problems": [
            {
                "id": f.id, "title": f.title, "kind": f.kind.value,
                "error": (f.last_error or "")[:200], "error_count": f.error_count,
            }
            for f in sorted((f for f in active if f.error_count), key=lambda f: -f.error_count)[:8]
        ],
    }

    # 雷达推荐：最近一周、过了显示下限的，分数最高的几条。
    pain_picks = []
    if conf.get("pain_enabled"):
        for entry, feed, sb, st in db.execute(
            _entry_select(uid, Entry, Feed, FeedSubscription, EntryState)
            .where(
                READER_FEEDS,
                Entry.pain_score.is_not(None),
                Entry.pain_score >= pain_min,
                Entry.pain_at >= now - timedelta(days=7),
            )
            .order_by(Entry.pain_score.desc(), Entry.published_at.desc())
            .limit(8)
        ).all():
            verdict = _loads(entry.pain_json) or {}
            pain_picks.append({
                **_entry_brief(entry, feed, sb, st),
                "score": entry.pain_score,
                "one_liner": verdict.get("one_liner"),
                "who": verdict.get("who"),
                "opportunity": verdict.get("opportunity"),
            })

    report = None
    # 日报现在只有管理员一份（每人一份放第二期）。
    latest = db.execute(
        select(DailyReport).order_by(DailyReport.report_date.desc()).limit(1)
    ).scalar_one_or_none() if admin else None
    if latest is not None:
        payload = _loads(latest.payload) or {}
        report = {
            "date": latest.report_date.isoformat(),
            "status": latest.status.value,
            "headline": payload.get("headline"),
            "overview": payload.get("overview"),
            "entry_count": latest.entry_count,
            "sections": [
                {"category": s.get("category"), "count": len(s.get("items") or [])}
                for s in (payload.get("sections") or [])
                if isinstance(s, dict)
            ],
        }

    # 出片统计：管理员看全部（和原来一样），其他人只看自己的。
    own = [] if admin else [CreateTask.owner_id == uid]
    status_counts = dict(
        db.execute(select(CreateTask.status, func.count(CreateTask.id)).where(*own).group_by(CreateTask.status)).all()
    )
    running = db.execute(
        select(CreateTask)
        .where(CreateTask.status == CreateTaskStatus.running, *own)
        .order_by(CreateTask.started_at)
        .limit(1)
    ).scalar_one_or_none()
    last_ready = db.execute(
        select(CreateTask)
        .where(CreateTask.status == CreateTaskStatus.ready, *own)
        .order_by(CreateTask.finished_at.desc().nulls_last())
        .limit(1)
    ).scalar_one_or_none()
    create = {
        **{s.value: int(status_counts.get(s, 0)) for s in CreateTaskStatus},
        "ready_today": int(
            db.scalar(
                select(func.count(CreateTask.id)).where(
                    CreateTask.status == CreateTaskStatus.ready, CreateTask.finished_at >= midnight, *own
                )
            )
            or 0
        ),
        "running_title": running.title if running else None,
        "last_ready": {"id": last_ready.id, "title": last_ready.title, "kind": last_ready.kind.value}
        if last_ready
        else None,
    }

    # 随手翻一条：过去 24 小时里随机挑一条，给首页一点意外。
    lucky = db.execute(
        _entry_select(uid, Entry, Feed, FeedSubscription, EntryState)
        # 回填进来的老文章 fetched_at 也是今天，按发布时间再卡一道，翻到的才是新东西。
        .where(real_feed, Entry.fetched_at >= day_ago, Entry.published_at >= now - timedelta(days=3))
        .order_by(func.random())
        .limit(1)
    ).first()

    return {
        "generated_at": now.isoformat(),
        "today": midnight.date().isoformat(),
        "pain_min_score": pain_min,
        "pain_enabled": bool(conf.get("pain_enabled")),
        "entries": entries,
        "hourly": hourly,
        "feeds": feeds,
        "pain_picks": pain_picks,
        "report": report,
        "create": create,
        "lucky": _entry_brief(*lucky) if lucky else None,
        "is_admin": admin,
    }
