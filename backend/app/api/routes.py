from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Entry, Feed, FeedKind
from ..services import runtime_settings
from ..services.ai import SummaryUnavailable, summarise
from ..services.translate import TranslationUnavailable, translate

router = APIRouter()


# --------------------------------------------------------------------- schemas
class FeedIn(BaseModel):
    kind: FeedKind
    external_id: str = Field(min_length=1, max_length=500)
    title: str | None = Field(default=None, max_length=300)
    folder: str | None = Field(default=None, max_length=120)


class FeedOut(BaseModel):
    id: int
    kind: FeedKind
    external_id: str
    title: str
    site_url: str | None
    folder: str | None
    is_active: bool
    unread: int
    last_fetched_at: datetime | None
    last_error: str | None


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
    summary: str | None
    translation: str | None
    published_at: datetime
    is_read: bool
    is_starred: bool


# ----------------------------------------------------------------------- feeds
@router.get("/feeds", response_model=list[FeedOut])
def list_feeds(db: Session = Depends(get_db)) -> list[FeedOut]:
    unread_counts = dict(
        db.execute(
            select(Entry.feed_id, func.count(Entry.id))
            .where(Entry.is_read.is_(False))
            .group_by(Entry.feed_id)
        ).all()
    )
    feeds = db.execute(select(Feed).order_by(Feed.folder, Feed.title)).scalars()
    return [
        FeedOut(
            id=f.id, kind=f.kind, external_id=f.external_id, title=f.title,
            site_url=f.site_url, folder=f.folder, is_active=f.is_active,
            unread=unread_counts.get(f.id, 0),
            last_fetched_at=f.last_fetched_at, last_error=f.last_error,
        )
        for f in feeds
    ]


@router.post("/feeds", response_model=FeedOut, status_code=201)
def add_feed(payload: FeedIn, db: Session = Depends(get_db)) -> FeedOut:
    existing = db.execute(
        select(Feed).where(Feed.kind == payload.kind, Feed.external_id == payload.external_id)
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(409, "feed already exists")

    feed = Feed(
        kind=payload.kind,
        external_id=payload.external_id,
        title=payload.title or payload.external_id,
        folder=payload.folder,
    )
    db.add(feed)
    db.commit()
    db.refresh(feed)
    return FeedOut(
        id=feed.id, kind=feed.kind, external_id=feed.external_id, title=feed.title,
        site_url=feed.site_url, folder=feed.folder, is_active=feed.is_active,
        unread=0, last_fetched_at=None, last_error=None,
    )


@router.delete("/feeds/{feed_id}", status_code=204)
def delete_feed(feed_id: int, db: Session = Depends(get_db)) -> Response:
    feed = db.get(Feed, feed_id)
    if not feed:
        raise HTTPException(404, "no such feed")
    db.delete(feed)
    db.commit()
    return Response(status_code=204)


@router.get("/feeds/{feed_id}/rss.xml")
def feed_as_rss(feed_id: int, db: Session = Depends(get_db)) -> Response:
    """Expose any feed -- including Telegram -- as standard RSS.

    Lets other readers subscribe to sources that have no feed of their own.
    """
    feed = db.get(Feed, feed_id)
    if not feed:
        raise HTTPException(404, "no such feed")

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
@router.get("/entries", response_model=list[EntryOut])
def list_entries(
    db: Session = Depends(get_db),
    feed_id: int | None = None,
    folder: str | None = None,
    kind: FeedKind | None = None,
    unread_only: bool = False,
    starred_only: bool = False,
    search: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    before: datetime | None = None,
) -> list[EntryOut]:
    stmt = select(Entry, Feed).join(Feed, Feed.id == Entry.feed_id)

    if feed_id is not None:
        stmt = stmt.where(Entry.feed_id == feed_id)
    if folder:
        stmt = stmt.where(Feed.folder == folder)
    if kind:
        stmt = stmt.where(Feed.kind == kind)
    if unread_only:
        stmt = stmt.where(Entry.is_read.is_(False))
    if starred_only:
        stmt = stmt.where(Entry.is_starred.is_(True))
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(Entry.title.ilike(pattern) | Entry.content_text.ilike(pattern))
    if before:
        stmt = stmt.where(Entry.published_at < before)

    # id breaks ties so pagination stays stable when a batch shares a timestamp.
    rows = db.execute(stmt.order_by(Entry.published_at.desc(), Entry.id.desc()).limit(limit)).all()
    return [
        EntryOut(
            id=e.id, feed_id=e.feed_id, feed_title=f.title, feed_kind=f.kind,
            title_translated=e.title_translated,
            title=e.title, url=e.url, author=e.author, content_html=e.content_html,
            summary=e.summary, translation=e.translation,
            published_at=e.published_at, is_read=e.is_read, is_starred=e.is_starred,
        )
        for e, f in rows
    ]


class MarkPayload(BaseModel):
    is_read: bool | None = None
    is_starred: bool | None = None


@router.patch("/entries/{entry_id}", response_model=EntryOut)
def update_entry(entry_id: int, payload: MarkPayload, db: Session = Depends(get_db)) -> EntryOut:
    entry = db.get(Entry, entry_id)
    if not entry:
        raise HTTPException(404, "no such entry")
    if payload.is_read is not None:
        entry.is_read = payload.is_read
    if payload.is_starred is not None:
        entry.is_starred = payload.is_starred
    db.commit()
    feed = db.get(Feed, entry.feed_id)
    return EntryOut(
        id=entry.id, feed_id=entry.feed_id, feed_title=feed.title, feed_kind=feed.kind,
        title_translated=entry.title_translated,
        title=entry.title, url=entry.url, author=entry.author, content_html=entry.content_html,
        summary=entry.summary, translation=entry.translation,
        published_at=entry.published_at, is_read=entry.is_read, is_starred=entry.is_starred,
    )


class MarkAllPayload(BaseModel):
    feed_id: int | None = None
    folder: str | None = None
    before: datetime | None = None


@router.post("/entries/mark-all-read")
def mark_all_read(payload: MarkAllPayload, db: Session = Depends(get_db)) -> dict[str, int]:
    stmt = update(Entry).where(Entry.is_read.is_(False))
    if payload.feed_id is not None:
        stmt = stmt.where(Entry.feed_id == payload.feed_id)
    if payload.folder:
        feed_ids = select(Feed.id).where(Feed.folder == payload.folder)
        stmt = stmt.where(Entry.feed_id.in_(feed_ids))
    stmt = stmt.where(Entry.published_at < (payload.before or datetime.now(timezone.utc)))

    result = db.execute(stmt.values(is_read=True))
    db.commit()
    return {"updated": result.rowcount or 0}


# ------------------------------------------------------------------ enrichment
@router.post("/entries/{entry_id}/summarize")
def summarize_entry(entry_id: int, db: Session = Depends(get_db)) -> dict[str, str]:
    entry = db.get(Entry, entry_id)
    if not entry:
        raise HTTPException(404, "no such entry")
    if entry.summary:
        return {"summary": entry.summary}
    try:
        entry.summary = summarise(entry.title, entry.content_text or "", conf=runtime_settings.load(db))
    except SummaryUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    db.commit()
    return {"summary": entry.summary}


@router.post("/entries/{entry_id}/translate")
def translate_entry(
    entry_id: int, target: str | None = None, db: Session = Depends(get_db)
) -> dict[str, str]:
    entry = db.get(Entry, entry_id)
    if not entry:
        raise HTTPException(404, "no such entry")
    # A stored translation is for the default language; an explicit target means
    # the reader asked for a different one, so redo it.
    if entry.translation and not target:
        return {"translation": entry.translation}
    try:
        result = translate(entry.content_text or entry.title, target, conf=runtime_settings.load(db))
    except TranslationUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    if not target:
        entry.translation = result
        db.commit()
    return {"translation": result}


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
    return {
        "ai_enabled": bool(conf.get("ai_enabled") and conf.get("ai_api_key")),
        "translate_enabled": str(conf.get("translate_provider") or "none").lower() != "none",
        "translate_target_lang": conf.get("translate_target_lang"),
        "telegram_enabled": settings.telegram_enabled,
    }
