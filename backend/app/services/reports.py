"""Daily report: the corpus it reads, the shape it produces, the queue between.

Generation itself does not happen here: the worker enqueues a pending row at the
configured hour, then its report pass claims the row and has the PydanticAI report
agent (services/agents/report.py) write it -- all inside the worker container. The
host-side `pi` runner that used to do this was removed on 2026-10-10.

This module owns the two contracts that depend on: what the corpus looks like going
out to the model, and what a valid payload looks like coming back. Both are
validated here rather than trusted, because the thing on the other side is a
language model and the failure mode of trusting one is a blank page in the UI
three days later.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import DailyReport, Entry, Feed, ReportStatus

logger = logging.getLogger(__name__)

DEFAULT_TZ = "Asia/Shanghai"

# Per-item excerpt in the corpus. 600 characters is roughly the point where a
# post stops being a headline and starts being an argument; past it the day's
# corpus grows faster than the digest gets better.
EXCERPT_CHARS = 600

# A runner that dies mid-generation leaves a row claimed. After this long the
# row is offered again rather than parking that day forever.
CLAIM_TIMEOUT = timedelta(minutes=30)

_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def get_tz(name: str | None = None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TZ)
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("unknown report timezone %r; falling back to %s", name, DEFAULT_TZ)
        return ZoneInfo(DEFAULT_TZ)


def today_in(tz: ZoneInfo) -> date:
    return datetime.now(tz).date()


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """The UTC instants bracketing a local calendar day.

    The server clock is UTC and the reader lives in Beijing, so "2026-09-08"
    means 2026-09-07T16:00Z to 2026-09-08T16:00Z. Getting this wrong shifts the
    whole report by eight hours and nothing else in the UI would show it.
    """
    start = datetime.combine(day, time.min, tzinfo=tz)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def _excerpt(entry: Entry) -> str:
    from .webpages import effective_content
    _, body = effective_content(entry)
    text = body if getattr(entry, "page_content_text", None) and entry.translation_source_chars == 0 else entry.translation or body or ""
    text = _WS.sub(" ", _TAGS.sub(" ", text)).strip()
    return text[:EXCERPT_CHARS]


def build_corpus(db: Session, day: date, tz: ZoneInfo) -> dict:
    """Everything published on `day`, compacted for a prompt.

    Deliberately not the raw entries: bodies are trimmed, HTML is stripped, and
    the translated title is preferred, so a day of 200+ items stays a prompt
    rather than a context-window problem.
    """
    start, end = day_bounds(day, tz)
    rows = db.execute(
        select(Entry, Feed)
        .join(Feed, Feed.id == Entry.feed_id)
        .where(Entry.published_at >= start, Entry.published_at < end)
        .order_by(Entry.published_at.desc())
    ).all()

    items = []
    for entry, feed in rows:
        item = {
            "id": entry.id,
            "title": entry.title_translated or entry.title,
            "source": feed.title,
            "group": feed.folder or "未分组",
            "kind": feed.kind.value,
            "url": entry.url,
            "excerpt": _excerpt(entry),
            "at": entry.published_at.astimezone(tz).strftime("%H:%M"),
        }
        if entry.title_translated and entry.title_translated != entry.title:
            item["title_original"] = entry.title
        if entry.pain_score:
            item["pain_score"] = entry.pain_score
        items.append(item)

    return {
        "date": day.isoformat(),
        "timezone": str(tz),
        "count": len(items),
        "groups": sorted({i["group"] for i in items}),
        "items": items,
    }


# --------------------------------------------------------------------- payload
def _text(value: object, limit: int) -> str:
    if value is None:
        return ""
    return _WS.sub(" ", str(value)).strip()[:limit]


def validate_payload(raw: object, day: date) -> dict:
    """Coerce a model's answer into the shape the UI and the PDF can render.

    Every field is optional coming in and present going out. A model that
    forgets `watchlist` should cost the reader nothing; a model that returns
    sections full of empty items should not produce a page of bullet holes,
    so empties are dropped and a report with no usable section is rejected
    outright rather than stored as a blank day.
    """
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        raise ValueError("日报内容不是一个 JSON 对象")

    sections = []
    for section in raw.get("sections") or []:
        if not isinstance(section, dict):
            continue
        items = []
        for item in section.get("items") or []:
            if not isinstance(item, dict):
                continue
            title = _text(item.get("title"), 300)
            if not title:
                continue
            entry_id = item.get("entry_id", item.get("id"))
            try:
                entry_id = int(entry_id)
            except (TypeError, ValueError):
                entry_id = None
            items.append(
                {
                    "entry_id": entry_id,
                    "title": title,
                    "source": _text(item.get("source"), 120),
                    "url": _text(item.get("url"), 2000) or None,
                    "note": _text(item.get("note"), 600),
                }
            )
        category = _text(section.get("category"), 120)
        if not category or not items:
            continue
        sections.append(
            {
                "category": category,
                "summary": _text(section.get("summary"), 1200),
                "items": items,
            }
        )

    if not sections:
        raise ValueError("日报里没有任何有效分类，判为生成失败")

    outline = []
    for row in raw.get("outline") or []:
        if isinstance(row, str):
            outline.append({"title": _text(row, 160), "hint": ""})
        elif isinstance(row, dict):
            title = _text(row.get("title"), 160)
            if title:
                outline.append({"title": title, "hint": _text(row.get("hint"), 300)})
    # A model that skipped the outline still gets one: the section list is the
    # outline, and rebuilding it costs nothing next to another round trip.
    if not outline:
        outline = [{"title": s["category"], "hint": s["summary"][:120]} for s in sections]

    watchlist = [_text(w, 300) for w in (raw.get("watchlist") or []) if _text(w, 300)]

    return {
        "date": day.isoformat(),
        "headline": _text(raw.get("headline"), 200),
        "overview": _text(raw.get("overview"), 2000),
        "outline": outline,
        "sections": sections,
        "watchlist": watchlist,
    }


# ----------------------------------------------------------------------- queue
def ensure_report(db: Session, day: date, *, force: bool = False) -> DailyReport:
    """Get the row for a day, queueing it if it needs generating.

    `force` re-queues a day that already has a report, which is what the regen
    button does. The old payload is kept until the new one lands, so a failed
    regeneration leaves the reader with yesterday's report rather than nothing.
    """
    report = db.execute(
        select(DailyReport).where(DailyReport.report_date == day)
    ).scalar_one_or_none()

    if report is None:
        report = DailyReport(report_date=day, status=ReportStatus.pending)
        db.add(report)
        db.flush()
        return report

    if force and report.status is not ReportStatus.running:
        report.status = ReportStatus.pending
        report.error = None
        report.requested_at = datetime.now(timezone.utc)
        report.started_at = None
    return report


def claim_next(db: Session) -> DailyReport | None:
    """Hand the host runner one job, or nothing.

    Also reclaims rows abandoned by a runner that died mid-generation; without
    that, one killed process means that day never gets a report and nothing in
    the UI explains why.
    """
    stale_before = datetime.now(timezone.utc) - CLAIM_TIMEOUT
    for report in db.execute(
        select(DailyReport)
        .where(DailyReport.status.in_([ReportStatus.pending, ReportStatus.running]))
        .order_by(DailyReport.report_date.desc())
    ).scalars():
        if report.status is ReportStatus.running:
            started = report.started_at
            # The column is TIMESTAMPTZ, so this is aware; the guard is for rows
            # written before it was, which compare as naive and would raise.
            if started is not None and started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if started is not None and started > stale_before:
                continue
            logger.warning("reclaiming stale report job for %s", report.report_date)
        report.status = ReportStatus.running
        report.started_at = datetime.now(timezone.utc)
        return report
    return None


def entry_count_for(db: Session, day: date, tz: ZoneInfo) -> int:
    start, end = day_bounds(day, tz)
    return (
        db.scalar(
            select(func.count(Entry.id)).where(
                Entry.published_at >= start, Entry.published_at < end
            )
        )
        or 0
    )


# ----------------------------------------------------------------------- result
def apply_result(
    db: Session, report: DailyReport, *, payload: object | None, model: str | None, error: str | None
) -> bool:
    """把一次生成的结果落到这一天上，返回「这次有没有新排一条日报视频」。

    宿主机 runner 回传（POST /reports/{day}/result）和 worker 里的代理（M4）走的是同一个函数：
    校验、存、然后触发下游（日报片、自动挑选、「日报生成完」触发的视频管线）。不提交，调用方提交。
    """
    # 下游三样都在 services 层，放函数里导入：createhub / flows 自己也要读日报，顶层导入会绕成环。
    from . import createhub, flows, runtime_settings

    day = report.report_date
    if error or payload is None:
        report.status = ReportStatus.failed
        report.error = (error or "没有返回内容")[:4000]
        return False
    try:
        clean = validate_payload(payload, day)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        # 内容不合法是生成那一方的失败，不是服务端错误：记在这一天上，界面能看到原因，下次重试。
        report.status = ReportStatus.failed
        report.error = f"日报内容不合法：{exc}"[:4000]
        return False

    report.payload = json.dumps(clean, ensure_ascii=False)
    report.status = ReportStatus.ready
    report.model = (model or "")[:120] or None
    report.error = None
    report.generated_at = datetime.now(timezone.utc)

    # 日报定稿就是 CreateHub 日报片的触发点（幂等：重新生成沿用同一条任务，失败的原地重排）。
    # 两个自动动作各挂一个设置（系统总览页上的两条连线），都能单独断开。
    # 日报片先排：认领按 id 先进先出，它要排在同一份日报挑出来的素材片前面。
    conf = runtime_settings.load(db, fresh=True)
    task_created = False
    if conf.get("createhub_daily_auto", True):
        _, task_created = createhub.enqueue_daily(db, day)
    # 自动挑选属于「素材视频」那条线：线的总开关关着就不挑（「现在挑一次」是人点的，不看它）。
    if conf.get("createhub_line_material", True) and conf.get("createhub_autoselect_enabled"):
        createhub.autoselect_from_report(db, clean, conf)
    # 视频管线（2026-10-05）：有「日报生成完」触发的管线各记一条 pending 运行，worker 一分钟内跑。
    # 包一层保存点、吞掉异常：管线那边出什么错，都不能让日报本身落不下来。
    try:
        with db.begin_nested():
            runs = flows.record_event(db, "report", {"report_date": day.isoformat()})
        if runs:
            logger.info("flow event report %s: %d pending run(s)", day, len(runs))
    except Exception:  # noqa: BLE001
        logger.exception("could not record flow event report %s", day)
    return task_created
