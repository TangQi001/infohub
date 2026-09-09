from __future__ import annotations

import json
from datetime import date, datetime, timezone
from email.utils import format_datetime
from urllib.parse import quote
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import DailyReport, Entry, Feed, FeedKind, Folder, ReportStatus
from ..services import report_pdf, reports, runtime_settings
from ..services.ai import SummaryUnavailable, summarise
from ..services.translate import TranslationUnavailable, translate

router = APIRouter()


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
    sort_order: int
    pain_scan: bool
    unread: int
    last_fetched_at: datetime | None
    last_error: str | None


def _feed_out(feed: Feed, unread: int = 0) -> FeedOut:
    return FeedOut(
        id=feed.id, kind=feed.kind, external_id=feed.external_id, title=feed.title,
        site_url=feed.site_url, folder=feed.folder, is_active=feed.is_active,
        sort_order=feed.sort_order, pain_scan=feed.pain_scan, unread=unread,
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
    summary: str | None
    translation: str | None
    published_at: datetime
    is_read: bool
    is_starred: bool
    pain_score: int | None = None
    pain: dict | None = None


def _entry_out(entry: Entry, feed: Feed) -> EntryOut:
    return EntryOut(
        id=entry.id, feed_id=entry.feed_id, feed_title=feed.title, feed_kind=feed.kind,
        title=entry.title, title_translated=entry.title_translated,
        url=entry.url, author=entry.author, content_html=entry.content_html,
        summary=entry.summary, translation=entry.translation,
        published_at=entry.published_at, is_read=entry.is_read, is_starred=entry.is_starred,
        pain_score=entry.pain_score, pain=_loads(entry.pain_json),
    )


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
    # sort_order first so the sidebar reflects what the user dragged; title
    # breaks ties, which is what every feed added before ordering existed has.
    feeds = db.execute(select(Feed).order_by(Feed.folder, Feed.sort_order, Feed.title)).scalars()
    return [_feed_out(f, unread_counts.get(f.id, 0)) for f in feeds]


# Community sources exist to be mined, so they arrive with scanning already on;
# an RSS feed of release notes does not.
_PAIN_BY_DEFAULT = {FeedKind.reddit, FeedKind.mediacrawler}


@router.post("/feeds", response_model=FeedOut, status_code=201)
def add_feed(payload: FeedIn, db: Session = Depends(get_db)) -> FeedOut:
    existing = db.execute(
        select(Feed).where(Feed.kind == payload.kind, Feed.external_id == payload.external_id)
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(409, "feed already exists")

    if payload.folder:
        _ensure_folder(db, payload.folder)

    feed = Feed(
        kind=payload.kind,
        external_id=payload.external_id,
        title=payload.title or payload.external_id,
        folder=payload.folder,
        sort_order=_next_feed_order(db, payload.folder),
        pain_scan=payload.kind in _PAIN_BY_DEFAULT,
    )
    db.add(feed)
    db.commit()
    db.refresh(feed)
    return _feed_out(feed)


class FeedPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    folder: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None
    pain_scan: bool | None = None


@router.patch("/feeds/{feed_id}", response_model=FeedOut)
def update_feed(feed_id: int, payload: FeedPatch, db: Session = Depends(get_db)) -> FeedOut:
    feed = db.get(Feed, feed_id)
    if not feed:
        raise HTTPException(404, "no such feed")

    if payload.title is not None:
        feed.title = payload.title.strip() or feed.title
    if payload.is_active is not None:
        feed.is_active = payload.is_active
        if payload.is_active:
            # Re-enabling a feed the back-off switched off has to clear the
            # counter too, or the next single failure parks it again.
            feed.error_count = 0
            feed.last_error = None
    if payload.pain_scan is not None:
        feed.pain_scan = payload.pain_scan
    if payload.folder is not None:
        target = payload.folder.strip() or None
        if target != feed.folder:
            if target:
                _ensure_folder(db, target)
            feed.folder = target
            feed.sort_order = _next_feed_order(db, target)

    db.commit()
    db.refresh(feed)
    unread = db.scalar(
        select(func.count(Entry.id)).where(Entry.feed_id == feed.id, Entry.is_read.is_(False))
    )
    return _feed_out(feed, unread or 0)


class FeedOrderPayload(BaseModel):
    """The feeds of one group, in the order the user just dropped them into."""

    folder: str | None = None
    feed_ids: list[int]


@router.post("/feeds/reorder")
def reorder_feeds(payload: FeedOrderPayload, db: Session = Depends(get_db)) -> dict[str, int]:
    target = (payload.folder or "").strip() or None
    if target:
        _ensure_folder(db, target)

    moved = 0
    for position, feed_id in enumerate(payload.feed_ids):
        feed = db.get(Feed, feed_id)
        if feed is None:
            continue
        feed.folder = target
        feed.sort_order = position
        moved += 1
    db.commit()
    return {"moved": moved}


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
    pain_only: bool = False,
    pain_min: int | None = Query(default=None, ge=0, le=100),
    search: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    before: datetime | None = None,
    before_score: int | None = Query(default=None, ge=0, le=100),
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
    if pain_only:
        threshold = pain_min if pain_min is not None else 1
        stmt = stmt.where(Entry.pain_score.is_not(None), Entry.pain_score >= threshold)
    elif pain_min is not None:
        stmt = stmt.where(Entry.pain_score >= pain_min)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(Entry.title.ilike(pattern) | Entry.content_text.ilike(pattern))
    if before:
        stmt = stmt.where(Entry.published_at < before)

    if pain_only:
        # The radar ranks by score, so it has to paginate by score too --
        # paging a score-ordered list with a timestamp cursor silently drops
        # rows. id breaks ties within a score.
        if before_score is not None:
            stmt = stmt.where(Entry.pain_score <= before_score)
            if before:
                stmt = stmt.where(
                    (Entry.pain_score < before_score) | (Entry.published_at < before)
                )
        stmt = stmt.order_by(Entry.pain_score.desc(), Entry.published_at.desc(), Entry.id.desc())
    else:
        # id breaks ties so pagination stays stable when a batch shares a timestamp.
        stmt = stmt.order_by(Entry.published_at.desc(), Entry.id.desc())

    rows = db.execute(stmt.limit(limit)).all()
    return [_entry_out(e, f) for e, f in rows]


@router.get("/entries/{entry_id}", response_model=EntryOut)
def read_entry(entry_id: int, db: Session = Depends(get_db)) -> EntryOut:
    """One entry by id. What the daily report links back into.

    A report item names an entry the digest is about, and following that link
    must work even when the entry is nowhere in the currently loaded page.
    """
    entry = db.get(Entry, entry_id)
    if not entry:
        raise HTTPException(404, "no such entry")
    return _entry_out(entry, db.get(Feed, entry.feed_id))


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
    return _entry_out(entry, db.get(Feed, entry.feed_id))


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


# --------------------------------------------------------------------- folders
class FolderOut(BaseModel):
    id: int
    name: str
    icon: str
    sort_order: int
    feed_count: int


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    icon: str = Field(default="", max_length=16)


def _ensure_folder(db: Session, name: str) -> Folder:
    """Get or create a group by name, appending it to the end of the sidebar.

    Called from the feed routes as well, so that assigning a feed to a group
    that only ever existed as a string on other feeds -- everything created
    before this table did -- brings it into the ordering rather than leaving it
    as a ghost the user cannot move.
    """
    name = name.strip()
    folder = db.execute(select(Folder).where(Folder.name == name)).scalar_one_or_none()
    if folder is not None:
        return folder
    last = db.scalar(select(func.max(Folder.sort_order)))
    folder = Folder(name=name, sort_order=(last or 0) + 1)
    db.add(folder)
    db.flush()
    return folder


def _next_feed_order(db: Session, folder: str | None) -> int:
    last = db.scalar(select(func.max(Feed.sort_order)).where(Feed.folder == folder))
    return (last or 0) + 1


def backfill_folders(db: Session) -> int:
    """Give every folder name that exists only on feeds a real row.

    The sidebar's groups used to be whatever distinct strings the feeds carried.
    Without this, an upgraded deployment would show its existing groups but let
    the user reorder none of them, because none of them exist as rows yet.
    """
    known = set(db.execute(select(Folder.name)).scalars())
    names = [
        n
        for n in db.execute(select(Feed.folder).where(Feed.folder.is_not(None)).distinct()).scalars()
        if n and n not in known
    ]
    for offset, name in enumerate(sorted(names)):
        db.add(Folder(name=name, sort_order=offset))
    return len(names)


@router.get("/folders", response_model=list[FolderOut])
def list_folders(db: Session = Depends(get_db)) -> list[FolderOut]:
    counts = dict(
        db.execute(
            select(Feed.folder, func.count(Feed.id))
            .where(Feed.folder.is_not(None))
            .group_by(Feed.folder)
        ).all()
    )
    folders = db.execute(select(Folder).order_by(Folder.sort_order, Folder.id)).scalars()
    return [
        FolderOut(
            id=f.id, name=f.name, icon=f.icon, sort_order=f.sort_order,
            feed_count=counts.get(f.name, 0),
        )
        for f in folders
    ]


@router.post("/folders", response_model=FolderOut, status_code=201)
def add_folder(payload: FolderIn, db: Session = Depends(get_db)) -> FolderOut:
    name = payload.name.strip()
    if db.execute(select(Folder).where(Folder.name == name)).scalar_one_or_none():
        raise HTTPException(409, "已经有同名分组了")
    last = db.scalar(select(func.max(Folder.sort_order)))
    folder = Folder(name=name, icon=payload.icon.strip(), sort_order=(last or 0) + 1)
    db.add(folder)
    db.commit()
    db.refresh(folder)
    return FolderOut(id=folder.id, name=folder.name, icon=folder.icon,
                     sort_order=folder.sort_order, feed_count=0)


class FolderPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    icon: str | None = Field(default=None, max_length=16)


@router.patch("/folders/{folder_id}", response_model=FolderOut)
def update_folder(folder_id: int, payload: FolderPatch, db: Session = Depends(get_db)) -> FolderOut:
    folder = db.get(Folder, folder_id)
    if not folder:
        raise HTTPException(404, "no such folder")

    if payload.icon is not None:
        folder.icon = payload.icon.strip()

    if payload.name is not None:
        new_name = payload.name.strip()
        if new_name and new_name != folder.name:
            clash = db.execute(
                select(Folder).where(Folder.name == new_name, Folder.id != folder_id)
            ).scalar_one_or_none()
            if clash:
                raise HTTPException(409, "已经有同名分组了")
            # Feeds hold the name, not the id, so a rename has to carry them
            # along or every feed in the group silently falls out of it.
            db.execute(update(Feed).where(Feed.folder == folder.name).values(folder=new_name))
            folder.name = new_name

    db.commit()
    db.refresh(folder)
    count = db.scalar(select(func.count(Feed.id)).where(Feed.folder == folder.name)) or 0
    return FolderOut(id=folder.id, name=folder.name, icon=folder.icon,
                     sort_order=folder.sort_order, feed_count=count)


@router.delete("/folders/{folder_id}", status_code=204)
def delete_folder(
    folder_id: int,
    delete_feeds: bool = False,
    db: Session = Depends(get_db),
) -> Response:
    """Remove a group. Its feeds move to ungrouped unless asked to go with it.

    Defaulting to keeping the feeds is the reversible choice: an accidental
    delete costs a drag back into a new group, not a re-subscription.
    """
    folder = db.get(Folder, folder_id)
    if not folder:
        raise HTTPException(404, "no such folder")

    if delete_feeds:
        for feed in db.execute(select(Feed).where(Feed.folder == folder.name)).scalars():
            db.delete(feed)
    else:
        db.execute(update(Feed).where(Feed.folder == folder.name).values(folder=None))

    db.delete(folder)
    db.commit()
    return Response(status_code=204)


class FolderOrderPayload(BaseModel):
    folder_ids: list[int]


@router.post("/folders/reorder")
def reorder_folders(payload: FolderOrderPayload, db: Session = Depends(get_db)) -> dict[str, int]:
    moved = 0
    for position, folder_id in enumerate(payload.folder_ids):
        folder = db.get(Folder, folder_id)
        if folder is None:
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


@router.get("/reports/jobs/next")
def claim_report_job(db: Session = Depends(get_db)) -> dict[str, object]:
    """Hand the host-side runner one day to generate, or nothing.

    Declared above `/reports/{day}`: FastAPI matches in declaration order, and
    the parameterised route would otherwise swallow "jobs" and reject it as a
    malformed date.
    """
    conf = runtime_settings.load(db)
    if not conf.get("report_enabled"):
        return {"job": None}

    report = reports.claim_next(db)
    if report is None:
        db.commit()
        return {"job": None}

    tz = reports.get_tz(str(conf.get("report_timezone") or ""))
    report.entry_count = reports.entry_count_for(db, report.report_date, tz)
    db.commit()
    return {
        "job": {
            "date": report.report_date.isoformat(),
            "entry_count": report.entry_count,
            "provider": conf.get("report_provider"),
            "model": conf.get("report_model"),
            "timezone": str(tz),
        }
    }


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
# What the host-side agent runner uses, alongside /reports/jobs/next above.
# Ordinary authenticated endpoints rather than a separate channel: the runner
# already needs the API to read the corpus, and one door is easier to reason
# about than two.
@router.get("/reports/{day}/corpus")
def report_corpus(day: date, db: Session = Depends(get_db)) -> dict:
    conf = runtime_settings.load(db)
    tz = reports.get_tz(str(conf.get("report_timezone") or ""))
    return reports.build_corpus(db, day, tz)


class ReportResult(BaseModel):
    payload: dict | None = None
    model: str | None = None
    error: str | None = None


@router.post("/reports/{day}/result", response_model=ReportOut)
def submit_report(day: date, body: ReportResult, db: Session = Depends(get_db)) -> ReportOut:
    report = _report_or_404(db, day)

    if body.error or body.payload is None:
        report.status = ReportStatus.failed
        report.error = (body.error or "runner 没有返回内容")[:4000]
        db.commit()
        db.refresh(report)
        return _report_out(report, full=False)

    try:
        payload = reports.validate_payload(body.payload, day)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        # A malformed payload is the runner's failure, not a 500 here: record
        # it against the day so the UI can show why, and let the next run retry.
        report.status = ReportStatus.failed
        report.error = f"日报内容不合法：{exc}"[:4000]
        db.commit()
        db.refresh(report)
        return _report_out(report, full=False)

    report.payload = json.dumps(payload, ensure_ascii=False)
    report.status = ReportStatus.ready
    report.model = (body.model or "")[:120] or None
    report.error = None
    report.generated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(report)
    return _report_out(report, full=True)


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
    has_key = bool(conf.get("ai_api_key"))
    return {
        "ai_enabled": bool(conf.get("ai_enabled") and has_key),
        "translate_enabled": str(conf.get("translate_provider") or "none").lower() != "none",
        "translate_target_lang": conf.get("translate_target_lang"),
        "telegram_enabled": settings.telegram_enabled,
        "report_enabled": bool(conf.get("report_enabled")),
        "pain_enabled": bool(conf.get("pain_enabled") and has_key),
        "pain_min_score": int(conf.get("pain_min_score") or 0),
        "mediacrawler_enabled": bool(str(conf.get("mediacrawler_url") or "").strip()),
    }
