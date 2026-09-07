"""Collection scheduler.

Runs as its own container so a slow fetch can never block the API. Each source
kind gets its own interval; a pass over one kind is skipped if the previous pass
is still running (`max_instances=1`).
"""
from __future__ import annotations

import logging
import signal
import time
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import delete, select

from .collectors.base import run_collector
from .collectors.github_trending import GithubTrendingCollector
from .collectors.hackernews import HackerNewsCollector
from .collectors.rss import RssCollector
from .collectors.telegram import collect_telegram
from .collectors.twitter import TwitterCollector
from .config import settings
from .db import init_db, session_scope
from .models import Entry, Feed, FeedKind
from .services import auto_translate, runtime_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("infohub.worker")

COLLECTORS = {
    FeedKind.rss: RssCollector(),
    FeedKind.github_trending: GithubTrendingCollector(),
    FeedKind.hackernews: HackerNewsCollector(),
}


def collect_kind(kind: FeedKind) -> None:
    with session_scope() as db:
        # The X bridge is user-configured, so this collector is built per pass
        # rather than once at import.
        if kind is FeedKind.twitter:
            collector = TwitterCollector(str(runtime_settings.load(db).get("twitter_bridge") or ""))
        else:
            collector = COLLECTORS[kind]
        feeds = list(
            db.execute(select(Feed).where(Feed.kind == kind, Feed.is_active.is_(True))).scalars()
        )
        total = 0
        for feed in feeds:
            total += run_collector(db, collector, feed)
            db.flush()
    logger.info("pass done kind=%s feeds=%d added=%d", kind.value, len(feeds), total)


def collect_telegram_pass() -> None:
    try:
        with session_scope() as db:
            collect_telegram(db)
    except Exception:
        logger.exception("telegram pass failed")


def auto_translate_pass() -> None:
    """Keep the bilingual backlog moving. Cheap no-op when disabled."""
    try:
        with session_scope() as db:
            conf = runtime_settings.load(db)
            if not conf.get("auto_translate_enabled"):
                return
            auto_translate.translate_pending(
                db,
                conf,
                limit=int(conf.get("auto_translate_batch") or 40),
                max_chars=int(conf.get("auto_translate_max_chars") or 4000),
            )
    except Exception:
        logger.exception("auto-translate pass failed")


def prune() -> None:
    """Drop old, unstarred entries so the database does not grow forever."""
    with session_scope() as db:
        days = int(runtime_settings.load(db).get("retention_days", settings.retention_days))
        if days <= 0:
            return
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        result = db.execute(
            delete(Entry).where(
                Entry.published_at < cutoff,
                Entry.is_starred.is_(False),
            )
        )
    logger.info("pruned %s entries older than %s days", result.rowcount, days)


# Job id -> settings key holding its interval.
INTERVAL_KEYS = {
    "rss": "rss_interval_minutes",
    "hn": "hackernews_interval_minutes",
    "gh": "github_interval_minutes",
    "telegram": "telegram_interval_minutes",
    "twitter": "twitter_interval_minutes",
}


def apply_schedule(scheduler) -> None:
    """Re-read intervals from the settings page and reschedule what changed.

    Without this, changing a collection interval in the UI would silently do
    nothing until someone restarted the worker.
    """
    with session_scope() as db:
        conf = runtime_settings.load(db)

    for job_id, key in INTERVAL_KEYS.items():
        job = scheduler.get_job(job_id)
        if job is None:
            continue
        minutes = max(int(conf.get(key) or 0), 1)
        current = getattr(job.trigger, "interval", None)
        if current is not None and current.total_seconds() == minutes * 60:
            continue
        job.reschedule("interval", minutes=minutes)
        logger.info("rescheduled %s to every %d min", job_id, minutes)


def main() -> None:
    init_db()
    scheduler = BackgroundScheduler(timezone="UTC")

    scheduler.add_job(
        collect_kind, "interval", minutes=settings.rss_interval_minutes,
        args=[FeedKind.rss], id="rss", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=10),
    )
    scheduler.add_job(
        collect_kind, "interval", minutes=settings.hackernews_interval_minutes,
        args=[FeedKind.hackernews], id="hn", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=20),
    )
    scheduler.add_job(
        collect_kind, "interval", minutes=settings.github_interval_minutes,
        args=[FeedKind.github_trending], id="gh", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=30),
    )
    scheduler.add_job(
        collect_kind, "interval", minutes=30,
        args=[FeedKind.twitter], id="twitter", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=60),
    )
    if settings.telegram_enabled:
        scheduler.add_job(
            collect_telegram_pass, "interval", minutes=settings.telegram_interval_minutes,
            id="telegram", max_instances=1, coalesce=True,
            next_run_time=datetime.now(timezone.utc) + timedelta(seconds=45),
        )
    scheduler.add_job(
        auto_translate_pass, "interval", minutes=2, id="auto_translate",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=75),
    )
    scheduler.add_job(prune, "interval", hours=24, id="prune", max_instances=1, coalesce=True)
    scheduler.add_job(
        apply_schedule, "interval", minutes=1, id="apply_schedule",
        args=[scheduler], max_instances=1, coalesce=True,
    )

    scheduler.start()
    apply_schedule(scheduler)
    logger.info("worker started; jobs=%s", [j.id for j in scheduler.get_jobs()])

    stopping = False

    def stop(signum, _frame):
        nonlocal stopping
        logger.info("signal %s received, shutting down", signum)
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        time.sleep(1)
    scheduler.shutdown(wait=True)


if __name__ == "__main__":
    main()
