"""Collection scheduler.

Runs as its own container so a slow fetch can never block the API. Each source
kind gets its own interval; a pass over one kind is skipped if the previous pass
is still running (`max_instances=1`).

The worker never talks to a model for the daily report. It only decides *when* a
day should be reported on and queues a row; the agent that writes it lives on
the host. See services/reports.py.
"""
from __future__ import annotations

import logging
import signal
import time
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import delete, select

from .collectors.base import Collector, run_collector
from .collectors.github_trending import GithubTrendingCollector
from .collectors.hackernews import HackerNewsCollector
from .collectors.mediacrawler import MediaCrawlerCollector
from .collectors.reddit import RedditCollector
from .collectors.rss import RssCollector
from .collectors.telegram import collect_telegram
from .collectors.twitter import TwitterCollector
from .config import settings
from .db import init_db, session_scope
from .models import DailyReport, Entry, Feed, FeedKind
from .services import auto_translate, pain, reports, runtime_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("infohub.worker")

COLLECTORS = {
    FeedKind.rss: RssCollector(),
    FeedKind.github_trending: GithubTrendingCollector(),
    FeedKind.hackernews: HackerNewsCollector(),
    FeedKind.reddit: RedditCollector(),
}


def _collector_for(kind: FeedKind, conf: dict) -> Collector:
    """Build the collector for a kind, including the ones configured at runtime."""
    if kind is FeedKind.twitter:
        # The X bridge is user-configured, so this collector is built per pass
        # rather than once at import.
        return TwitterCollector(str(conf.get("twitter_bridge") or ""))
    if kind is FeedKind.mediacrawler:
        return MediaCrawlerCollector(str(conf.get("mediacrawler_url") or ""))
    return COLLECTORS[kind]


def collect_kind(kind: FeedKind) -> None:
    """One pass over every active feed of a kind.

    A session is opened per feed rather than one for the whole pass. Two reasons,
    and the second is the one that forced it: partial progress survives a restart
    mid-pass, and a paced collector sleeps between feeds -- holding a transaction
    open across a 75-second sleep would leave an idle-in-transaction connection
    on the database for minutes at a time.
    """
    with session_scope() as db:
        conf = runtime_settings.load(db)
        collector = _collector_for(kind, conf)
        feed_ids = list(
            db.execute(
                select(Feed.id)
                .where(Feed.kind == kind, Feed.is_active.is_(True))
                .order_by(Feed.id)
            ).scalars()
        )

    total = 0
    for index, feed_id in enumerate(feed_ids):
        if collector.pace_seconds and index:
            time.sleep(collector.pace_seconds)
        with session_scope() as db:
            feed = db.get(Feed, feed_id)
            # It may have been deleted or switched off while the pass was pacing.
            if feed is not None and feed.is_active:
                total += run_collector(db, collector, feed)

    logger.info("pass done kind=%s feeds=%d added=%d", kind.value, len(feed_ids), total)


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


def pain_pass() -> None:
    """Score the community backlog. No-op unless switched on and a key is set."""
    try:
        with session_scope() as db:
            conf = runtime_settings.load(db)
            if not conf.get("pain_enabled"):
                return
            pain.score_pending(
                db,
                conf,
                limit=int(conf.get("pain_limit") or 30),
                batch=max(int(conf.get("pain_batch") or 6), 1),
            )
    except Exception:
        logger.exception("pain scoring pass failed")


def report_pass() -> None:
    """Queue yesterday's report once the configured hour has passed.

    Hourly rather than a cron trigger at the exact hour, because the hour is a
    runtime setting: a cron trigger would need rescheduling every time it
    changed, and a missed firing (container restarting at 07:00) would silently
    skip a day. Checking "is it past the hour and is yesterday missing" is
    idempotent, so it also self-heals after downtime.
    """
    try:
        with session_scope() as db:
            conf = runtime_settings.load(db)
            if not conf.get("report_enabled"):
                return
            tz = reports.get_tz(str(conf.get("report_timezone") or ""))
            now_local = datetime.now(tz)
            if now_local.hour < int(conf.get("report_hour") or 7):
                return

            target = now_local.date() - timedelta(days=1)
            existing = db.execute(
                select(DailyReport).where(DailyReport.report_date == target)
            ).scalar_one_or_none()
            if existing is not None:
                return
            if reports.entry_count_for(db, target, tz) == 0:
                # Nothing was collected that day (fresh deployment, or downtime).
                # Queueing it would spend a model call to say so.
                return
            reports.ensure_report(db, target)
            logger.info("queued daily report for %s", target)
    except Exception:
        logger.exception("report scheduling pass failed")


def prune() -> None:
    """Drop old, unstarred entries so the database does not grow forever."""
    with session_scope() as db:
        conf = runtime_settings.load(db)
        days = int(conf.get("retention_days", settings.retention_days))
        if days > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(days=days)
            result = db.execute(
                delete(Entry).where(
                    Entry.published_at < cutoff,
                    Entry.is_starred.is_(False),
                )
            )
            logger.info("pruned %s entries older than %s days", result.rowcount, days)

        report_days = int(conf.get("report_retention_days") or 0)
        if report_days > 0:
            tz = reports.get_tz(str(conf.get("report_timezone") or ""))
            cutoff_date = reports.today_in(tz) - timedelta(days=report_days)
            dropped = db.execute(
                delete(DailyReport).where(DailyReport.report_date < cutoff_date)
            )
            logger.info("pruned %s reports older than %s days", dropped.rowcount, report_days)


# Job id -> settings key holding its interval.
INTERVAL_KEYS = {
    "rss": "rss_interval_minutes",
    "hn": "hackernews_interval_minutes",
    "gh": "github_interval_minutes",
    "telegram": "telegram_interval_minutes",
    "twitter": "twitter_interval_minutes",
    "reddit": "reddit_interval_minutes",
    "mediacrawler": "mediacrawler_interval_minutes",
    "pain": "pain_interval_minutes",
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
    scheduler.add_job(
        collect_kind, "interval", minutes=30,
        args=[FeedKind.reddit], id="reddit", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=90),
    )
    scheduler.add_job(
        collect_kind, "interval", minutes=60,
        args=[FeedKind.mediacrawler], id="mediacrawler", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=120),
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
    scheduler.add_job(
        pain_pass, "interval", minutes=10, id="pain",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=150),
    )
    scheduler.add_job(
        report_pass, "interval", minutes=60, id="report",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=180),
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
