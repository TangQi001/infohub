"""CreateHub queue logic: turning stars and daily reports into video tasks.

The video itself is produced by the existing Video Auto pipeline on the host
(headless `pi` driving the runtime, same as 20260731VideoGenerate's daily
batch) -- the API only ever queues and reads. That is the same container/runner
split the daily report uses, and for the same reason: the agent is a host
binary with the user's credentials, not something a web-facing container
should be able to execute.

Idempotency contract (what the rest of the code relies on):

* one task per entry, ever (partial unique index in the model);
* one task per report day, ever;
* starring an already-starred entry, or a ready/running task, changes nothing;
* re-starring (or a manual enqueue) re-queues a *failed* task in place,
  because the slug -- and therefore the runtime project directory -- stays
  the same and the pipeline resumes idempotently.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import CreateTask, CreateTaskKind, CreateTaskStatus, Entry, Feed

# A video legitimately runs for up to ~2h; a claim older than this means the
# runner died mid-task and the slot is free again. The runner passes its own
# value so both sides can be tuned from the deployment without a code change.
DEFAULT_CLAIM_TIMEOUT = 3 * 60 * 60


def _now() -> datetime:
    return datetime.now(timezone.utc)


def slug_for_material(entry: Entry) -> str:
    """`info-<yyyymmdd>-m<entry id>` -- unique per entry, stable across retries."""
    return f"info-{entry.published_at:%Y%m%d}-m{entry.id}"


def slug_for_daily(day: date) -> str:
    return f"info-daily-{day:%Y%m%d}"


def _material_extra(entry: Entry) -> str:
    """The 补充信息 block for the prompt.

    Body text first (the agent fetches the live page too, but a snippet makes
    the source-brief robust against paywalls and dead links), then the Chinese
    title if the translator produced one -- it is a better narration anchor
    than a raw English title.
    """
    parts: list[str] = []
    body = (entry.summary or entry.content_text or "").strip()
    if body:
        parts.append(body[:1500])
    if entry.title_translated and entry.title_translated != entry.title:
        parts.append(f"中文标题：{entry.title_translated}")
    return "\n".join(parts)


def enqueue_material(db: Session, entry: Entry) -> tuple[CreateTask, bool]:
    """Queue (or re-queue) one entry as source material. Returns (task, created)."""
    task = db.execute(
        select(CreateTask).where(
            CreateTask.kind == CreateTaskKind.material, CreateTask.entry_id == entry.id
        )
    ).scalar_one_or_none()
    if task is not None:
        if task.status == CreateTaskStatus.failed:
            task.status = CreateTaskStatus.pending
            task.error = None
            task.requested_at = _now()
            return task, True
        return task, False

    feed = db.get(Feed, entry.feed_id)
    task = CreateTask(
        kind=CreateTaskKind.material,
        status=CreateTaskStatus.pending,
        entry_id=entry.id,
        slug=slug_for_material(entry),
        title=(entry.title or entry.title_translated or "(无标题)")[:600],
        source=(feed.title if feed else None),
        url=entry.url,
        extra=_material_extra(entry) or None,
    )
    db.add(task)
    db.flush()
    return task, True


def enqueue_daily(db: Session, day: date) -> tuple[CreateTask, bool]:
    """Queue (or re-queue) one day's report as a video. Returns (task, created)."""
    task = db.execute(
        select(CreateTask).where(
            CreateTask.kind == CreateTaskKind.daily, CreateTask.report_date == day
        )
    ).scalar_one_or_none()
    if task is not None:
        if task.status == CreateTaskStatus.failed:
            task.status = CreateTaskStatus.pending
            task.error = None
            task.requested_at = _now()
            return task, True
        return task, False

    task = CreateTask(
        kind=CreateTaskKind.daily,
        status=CreateTaskStatus.pending,
        report_date=day,
        slug=slug_for_daily(day),
        title=f"每日日报 {day.isoformat()}",
        source="InfoHub 每日日报",
    )
    db.add(task)
    db.flush()
    return task, True


def claim_next(
    db: Session,
    claim_timeout: int = DEFAULT_CLAIM_TIMEOUT,
    daily_limit: int | None = None,
    today: date | None = None,
) -> CreateTask | None:
    """Hand out the oldest pending task, FIFO across both kinds.

    Re-arms stale `running` rows first: the runner holds a host-side lock while
    it works, so a task in `running` means "some runner claimed this", and one
    older than the timeout means "that runner is gone". Without the sweep a
    killed runner would park the queue's head forever.

    `daily_limit` + `today` (the runner's local date -- the container should
    not guess timezones) cap how many daily-report videos one day may spend.
    The check happens at claim time and skips over capped dailies rather than
    rejecting them: a claimed-then-skipped task would sit in `running` until
    the stale sweep, which is exactly the deadlock this must not create.
    """
    cutoff = _now() - timedelta(seconds=claim_timeout)
    stale = db.execute(
        select(CreateTask).where(
            CreateTask.status == CreateTaskStatus.running,
            CreateTask.started_at.is_not(None),
            CreateTask.started_at < cutoff,
        )
    ).scalars()
    for task in stale:
        task.status = CreateTaskStatus.pending
        task.started_at = None

    def _oldest(kind: CreateTaskKind | None = None) -> CreateTask | None:
        stmt = select(CreateTask).where(CreateTask.status == CreateTaskStatus.pending)
        if kind is not None:
            stmt = stmt.where(CreateTask.kind == kind)
        return db.execute(stmt.order_by(CreateTask.id).limit(1)).scalar_one_or_none()

    task = _oldest()
    if (
        task is not None
        and task.kind is CreateTaskKind.daily
        and daily_limit is not None
        and today is not None
    ):
        used = db.scalar(
            select(func.count(CreateTask.id)).where(
                CreateTask.kind == CreateTaskKind.daily,
                CreateTask.report_date >= today,
                CreateTask.status.in_(
                    [CreateTaskStatus.pending, CreateTaskStatus.running, CreateTaskStatus.ready]
                ),
            )
        )
        if (used or 0) >= daily_limit:
            # Budget for report videos is spent today; material videos are not
            # affected, and the daily stays pending for a later window.
            task = _oldest(CreateTaskKind.material)
    if task is None:
        return None

    task.status = CreateTaskStatus.running
    task.started_at = _now()
    return task
