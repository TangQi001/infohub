"""Collection scheduler.

Runs as its own container so a slow fetch can never block the API. Each source
kind gets its own interval; a pass over one kind is skipped if the previous pass
is still running (`max_instances=1`).

The worker never talks to a model for the daily report. It only decides *when* a
day should be reported on and queues a row; the agent that writes it lives on
the host. See services/reports.py.
"""
from __future__ import annotations

import importlib.util
import logging
import signal
import threading
import time
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import delete, select

from .collectors import schedule
from .collectors.base import Collector, fetched_recently, run_collector
from .collectors.epwk import EpwkCollector
from .collectors.github_trending import GithubTrendingCollector
from .collectors.douyin_hot import DouyinHotCollector
from .collectors.hackernews import HackerNewsCollector
from .collectors.reddit import RedditCollector
from .collectors.rss import RssCollector
from .collectors.telegram import collect_telegram
from .collectors.twitter import TwitterCollector
from .collectors.v2ex import V2exCollector
from .collectors.x_search import XSearchCollector
from .collectors.xhs_hot_60s import XhsHot60sCollector
from .collectors.website import WebsiteCollector
from .collectors import design as design_sites
from .config import settings
from . import plugins
from .db import init_db, session_scope
from .models import DailyReport, Entry, EntryState, Feed, FeedKind
from .services import auto_translate, createhub, flows, flows_migrate, folder_digests, pain, pipelines, reports, runtime_settings
from .services import archive

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("infohub.worker")
# APScheduler 每跑一个任务记两行 INFO（每分钟二十来行、一天三万行），真正的告警被淹掉。只留 WARNING 以上。
logging.getLogger("apscheduler").setLevel(logging.WARNING)

COLLECTORS = {
    FeedKind.website: WebsiteCollector(),
    FeedKind.rss: RssCollector(),
    FeedKind.github_trending: GithubTrendingCollector(),
    FeedKind.hackernews: HackerNewsCollector(),
    FeedKind.reddit: RedditCollector(),
    FeedKind.douyin_hot: DouyinHotCollector(),
    # 第三方接口（60s.viki.moe），随时可能失效；失败会计入错误数，不会静默。
    FeedKind.xhs_hot_60s: XhsHot60sCollector(),
    FeedKind.v2ex: V2exCollector(),
    # 审美专栏：定时由 design_pass 管（每天固定钟点），这里登记是为了「立即抓取」和新加源的首抓。
    FeedKind.design: design_sites.DesignCollector(),
}


def _collector_for(kind: FeedKind, conf: dict) -> Collector:
    """Build the collector for a kind, including the ones configured at runtime."""
    if kind is FeedKind.twitter:
        # 2026-10-10：有 X 账号的 auth_token 就直连 X 网页版接口（和 X 搜索共用），
        # 没有才走老的桥接地址（自建 RSSHub / Nitter）。每轮按设置现建。
        return TwitterCollector(
            str(conf.get("twitter_bridge") or ""),
            auth_token=str(conf.get("x_search_auth_token") or ""),
            data_dir=str(settings.data_dir),
        )
    # 需求雷达里要账号的几类：每轮按设置现建，改了设置下一轮就生效（小红书 / 国内平台搜索在 browser 容器里，
    # modules/browser/collect.py，这里不碰）；
    # 一轮里碰墙后后面的词不再请求，这个状态也只活一轮。
    if kind is FeedKind.x_search:
        return XSearchCollector(
            str(conf.get("x_search_auth_token") or ""),
            per_query=int(conf.get("x_search_per_query") or 20),
            data_dir=settings.data_dir,
        )
    if kind is FeedKind.epwk:
        return EpwkCollector(details_per_category=int(conf.get("epwk_details") or 0))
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
    asked = 0
    for feed_id in feed_ids:
        with session_scope() as db:
            feed = db.get(Feed, feed_id)
            # It may have been deleted or switched off while the pass was pacing.
            if feed is None or not feed.is_active or fetched_recently(collector, feed, conf):
                continue
        if collector.pace_seconds and asked:
            time.sleep(collector.pace_seconds)
        asked += 1
        with session_scope() as db:
            feed = db.get(Feed, feed_id)
            if feed is not None and feed.is_active:
                total += run_collector(db, collector, feed)

    logger.info("pass done kind=%s feeds=%d added=%d", kind.value, len(feed_ids), total)
    if total:
        kick_translate()


# 审美专栏：RSS 失败（403 / 超时）后隔多久再试。只在进程里记，重启就清。
DESIGN_RETRY_SECONDS = 30 * 60
_design_retry_at: dict[int, float] = {}
_design_cover_cursor: int | None = None


def backfill_design_covers() -> None:
    """Work through existing covers in small batches, newest entries first."""
    global _design_cover_cursor
    query = (select(Entry.id, Entry.content_html).join(Feed)
             .where(Feed.kind == FeedKind.design, Entry.content_html.is_not(None))
             .order_by(Entry.id.desc()).limit(32))
    if _design_cover_cursor is not None:
        query = query.where(Entry.id < _design_cover_cursor)
    with session_scope() as db:
        rows = db.execute(query).all()
    design_sites.cache_covers(body for _, body in rows)
    _design_cover_cursor = rows[-1][0] if rows else None


def design_pass() -> None:
    """审美专栏：每天过了设定钟点，把今天还没抓的站点各抓一轮。Dribbble 归 browser 容器。"""
    try:
        with session_scope() as db:
            conf = runtime_settings.load(db)
            feeds = db.execute(
                select(Feed).where(Feed.kind == FeedKind.design, Feed.is_active.is_(True)).order_by(Feed.id)
            ).scalars().all()
            due = [f.id for f in feeds
                   if not design_sites.browser_only(f) and design_sites.is_due(f, conf)
                   and _design_retry_at.get(f.id, 0) <= time.time()]
        collector = design_sites.DesignCollector()
        for feed_id in due:
            with session_scope() as db:
                feed = db.get(Feed, feed_id)
                if feed is None or not feed.is_active:
                    continue
                run_collector(db, collector, feed)
                if feed.last_error:
                    _design_retry_at[feed_id] = time.time() + DESIGN_RETRY_SECONDS
        backfill_design_covers()
    except Exception:
        logger.exception("design pass failed")


def collect_telegram_pass() -> None:
    try:
        with session_scope() as db:
            collect_telegram(db)
    except Exception:
        logger.exception("telegram pass failed")


_translate_lock = threading.Lock()


def auto_translate_pass() -> None:
    """Keep the bilingual backlog moving. Cheap no-op when disabled.

    也会在抓到新内容、GitHub README 到手后立刻调一次（不用等 2 分钟的定时轮），
    让你打开时已经是译好的。已有一轮在跑就直接跳过，免得同一批条目被翻译两遍。
    """
    if not _translate_lock.acquire(blocking=False):
        return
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
    finally:
        _translate_lock.release()


def kick_translate() -> None:
    """后台线程里立刻跑一轮翻译：不拖住调用方（README 通道要保持独立，采集也不该等翻译）。"""
    if not _translate_lock.locked():
        threading.Thread(target=auto_translate_pass, name="translate-kick", daemon=True).start()


def github_readme_then_translate() -> None:
    """README 到手就翻译，别让新上榜的项目等到下一个 2 分钟周期。没抓到新的就不额外触发。"""
    from .services.webpages.github import run_pass as github_page_pass
    if github_page_pass():
        kick_translate()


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


def folder_digest_pass() -> None:
    """定时检查开启了每日日报的文件夹，到了设定钟点自动生成当日 AI 日报。"""
    try:
        generated = folder_digests.scheduled_pass()
        if generated:
            logger.info("folder digest pass generated %d digest(s)", generated)
    except Exception:
        logger.exception("folder digest pass failed")


def report_pass() -> None:
    """Queue yesterday's report once the configured hour has passed.

    Polled (every minute, see main) rather than a cron trigger at the exact
    hour, because the hour is a runtime setting: a cron trigger would need
    rescheduling every time it changed, and a missed firing (container
    restarting at 08:00) would silently skip a day. Checking "is it past the
    hour and is yesterday missing" is idempotent, so it also self-heals after
    downtime.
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


def report_write_pass() -> None:
    """日报由这里的 PydanticAI 代理写（M4，2026-10-09 起；宿主机上 pi 那条路 10-10 删了）。

    三段各用各的事务：认领（改成 running，立刻提交，别人看得到）→ 调模型（几分钟，不占数据库连接）
    → 落结果。模型调用失败也照样落一个 failed，界面上能看到原因。
    """
    from .services.agents.registry import ModelUnavailable
    from .services.agents.report import write_report

    for _ in range(2):  # 一轮最多补两天，和原来 runner 的 --max-jobs 一样
        try:
            with session_scope() as db:
                conf = runtime_settings.load(db, fresh=True)
                if not conf.get("report_enabled"):
                    return
                report = reports.claim_next(db)
                if report is None:
                    return
                day = report.report_date
                tz = reports.get_tz(str(conf.get("report_timezone") or ""))
                report.entry_count = reports.entry_count_for(db, day, tz)
                # 没单独设日报模型就用默认模型（新装两个都要先在「AI 供应商」里登记）。
                spec = str(conf.get("model_infohub_report") or conf.get("ai_model") or "").strip()
                count = report.entry_count
            logger.info("writing daily report %s (%s entries) with %s", day, count, spec)

            payload, error = None, None
            if not count:
                error = "这一天没有抓到任何内容，无法生成日报"
            else:
                try:
                    with session_scope() as db:
                        corpus = reports.build_corpus(db, day, tz)
                        payload = write_report(db, day, corpus, spec)
                except ModelUnavailable as exc:
                    error = str(exc)

            with session_scope() as db:
                report = db.execute(select(DailyReport).where(DailyReport.report_date == day)).scalar_one()
                reports.apply_result(db, report, payload=payload, model=spec, error=error)
                status, why = report.status.value, report.error
            if status == "ready":
                logger.info("daily report %s ready", day)
            else:
                logger.error("daily report %s failed: %s", day, why)
        except Exception:
            logger.exception("report writing pass failed")
            return


def pipeline_pass() -> None:
    """到日报的钟点之后，把每条开着的视频管线今天的片子补够（管线页上的「每天几条」）。

    轮询、按北京时间（日报时区）算「今天」、错过了自己补。
    管线指向的文件夹要挂进 worker 容器（docker-compose.yml），不然这里只会报「没挂进来」。
    """
    try:
        with session_scope() as db:
            conf = runtime_settings.load(db)
            tz = reports.get_tz(str(conf.get("report_timezone") or ""))
            done = pipelines.pipeline_pass(db, conf, tz)
            db.commit()
            for pipe, tasks in done:
                logger.info(
                    "pipeline %s「%s」queued %d video(s): %s",
                    pipe.id, pipe.name, len(tasks), ", ".join(f"{t.slug}({t.title})" for t in tasks),
                )
    except Exception:
        logger.exception("pipeline scheduling pass failed")


def flows_pass() -> None:
    """节点式视频管线（services/flows.py，docs/flows.md）：每分钟一次。

    1. 定时触发：过了点、今天还没跑过的节点各记一条运行（按日报时区算「今天」）；
    2. 把 pending 的运行一条一条跑掉——定时的、接口里记下的事件（日报生成完、收藏一篇）、
       手动跑但带 AI 挑选的。每条一个会话，一条出错只记它自己失败，别的照跑。
    """
    try:
        with session_scope() as db:
            conf = runtime_settings.load(db)
            tz = reports.get_tz(str(conf.get("report_timezone") or ""))
            runs = flows.schedule_pass(db, conf, tz)
            if runs:
                logger.info("flows: %d scheduled run(s) due", len(runs))
    except Exception:
        logger.exception("flows schedule pass failed")
    try:
        for r in flows.run_pending(session_scope):
            logger.info("flows: run %s pipeline %s → %s: %s", r["id"], r.get("pipeline_id"), r["status"], r["summary"])
    except Exception:
        logger.exception("flows run pass failed")


def flows_startup() -> None:
    """worker 起来时：上一个 worker 跑到一半的运行记成失败；五条写死的自动线迁成管线（只迁一次）。"""
    try:
        with session_scope() as db:
            n = flows.fail_stale_running(db)
            if n:
                logger.warning("flows: marked %d interrupted run(s) failed", n)
    except Exception:
        logger.exception("flows: could not clean interrupted runs")
    try:
        with session_scope() as db:
            steps = flows_migrate.migrate(db)
            if steps is not None:
                logger.info("flows: migrated %d pipeline(s); old auto switches turned off", len(steps))
    except Exception:
        logger.exception("flows migration failed; old auto lines keep running until it succeeds")


def desk_startup() -> None:
    """稿件台搬进数据库（M6，2026-10-09）：老的 factory 目录条目按 slug 抄进任务表，只迁一次。"""
    from .services import desk

    try:
        with session_scope() as db:
            n = desk.migrate(db)
            if n is not None:
                logger.info("desk: migrated %d factory item(s) into create_tasks", n)
    except Exception:
        logger.exception("desk migration failed; will retry on next start")


def archive_pass() -> None:
    """把新条目和网络教程存进文章存档（services/archive.py），条目到期被 prune 删了存档里还在。

    第一次跑要补存一万多条：一批 2000 条一提交，90 秒预算内存几批算几批，剩下的下一轮接着存。
    """
    try:
        res = archive.run_pass(session_scope, budget_seconds=90.0)
        if res.busy:
            logger.info("archive pass skipped: another pass is running")
            return
        logger.info(
            "archive pass: entries=%d (left %d) web new=%d updated=%d (left %d) images=%d trained=%s %.1fs%s",
            res.entries, res.entries_left, res.web_new, res.web_updated, res.web_left, res.blobs_new,
            ",".join(res.trained) or "-", res.seconds,
            (" errors=" + " | ".join(res.errors)) if res.errors else "",
        )
    except Exception:
        logger.exception("archive pass failed")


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
                    # 多用户：任何一个人收藏着的都留着（收藏在 entry_states 里）。
                    Entry.id.not_in(select(EntryState.entry_id).where(EntryState.is_starred.is_(True))),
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


# Job id -> settings key holding its interval. 采集模块的间隔来自 collectors/schedule.py 的登记表，
# 加一个采集模块不用再改这里；pain 是评分任务，不是采集模块。
INTERVAL_KEYS = {**schedule.interval_keys(), "pain": "pain_interval_minutes"}

# 需求雷达的四类：(job id, kind, 启动后多久跑第一轮)。间隔都由设置页控制（apply_schedule）；
# 按天的几类在采集器里还有「距上次抓取不足一个间隔就跳过」的保护，重启不会多搜一轮。
RADAR_JOBS = (
    ("v2ex", FeedKind.v2ex, 40),
    ("epwk", FeedKind.epwk, 50),
    ("x_search", FeedKind.x_search, 70),
)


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


def publishhub_report_pass() -> None:
    try:
        from .services import publishhub_reports
        with session_scope() as db:
            publishhub_reports.run_due(db)
    except Exception:
        logger.exception("PublishHub daily report failed; will retry on the next pass")


def main() -> None:
    init_db()
    # 先迁移、再起定时器：迁移要在 pipeline_pass 第一次跑之前关掉旧开关。
    flows_startup()
    desk_startup()
    scheduler = BackgroundScheduler(timezone="UTC")
    from .services.ai_pages import run_pass as ai_page_pass
    scheduler.add_job(github_readme_then_translate, "interval", seconds=20, id="github_readmes",
                      max_instances=1, coalesce=True,
                      next_run_time=datetime.now(timezone.utc) + timedelta(seconds=10))
    scheduler.add_job(ai_page_pass, "interval", minutes=1, id="ai_pages",
                      max_instances=1, coalesce=True,
                      next_run_time=datetime.now(timezone.utc) + timedelta(seconds=90))

    # 日报代理（M4）：排了队的日报两分钟内开写。一份要几分钟，max_instances=1 不会叠着跑。
    scheduler.add_job(
        plugins.gated("daily_report", report_write_pass), "interval", minutes=2, id="report_write", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=45),
    )
    scheduler.add_job(
        collect_kind, "interval", minutes=settings.rss_interval_minutes,
        args=[FeedKind.rss], id="rss", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=10),
    )
    scheduler.add_job(
        collect_kind, "interval", minutes=60, args=[FeedKind.website], id="website",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=15),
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
        args=[FeedKind.douyin_hot], id="douyin_hot", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=25),
    )
    scheduler.add_job(
        collect_kind, "interval", minutes=120,
        args=[FeedKind.xhs_hot_60s], id="xhs_hot_60s", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=35),
    )
    # 间隔必须一开始就按设置给：给个占位值再让 apply_schedule 改，reschedule 会把下一轮
    # 推到「现在 + 一个间隔」，按天的源就要等一整天才跑第一轮（2026-09-30 实测踩到）。
    # 重启后不会多搜一轮，靠的是采集器里的 fetched_recently。
    with session_scope() as db:
        conf = runtime_settings.load(db)
    for job_id, kind, delay in RADAR_JOBS:
        scheduler.add_job(
            collect_kind, "interval", minutes=max(int(conf.get(INTERVAL_KEYS[job_id]) or 0), 1),
            args=[kind], id=job_id, max_instances=1, coalesce=True,
            next_run_time=datetime.now(timezone.utc) + timedelta(seconds=delay),
        )
    if settings.telegram_enabled:
        scheduler.add_job(
            collect_telegram_pass, "interval", minutes=settings.telegram_interval_minutes,
            id="telegram", max_instances=1, coalesce=True,
            next_run_time=datetime.now(timezone.utc) + timedelta(seconds=45),
        )
    # 登记表里有、上面没有单独排的采集模块（新加的模块）：按设置里的间隔自动排上。
    for m in schedule.COLLECT_MODULES:
        if m.runs_in != "worker" or m.job == "telegram" or scheduler.get_job(m.job) is not None:
            continue
        try:
            kind = FeedKind(m.kind)
        except ValueError:
            logger.warning("collect module %s: unknown feed kind %s, not scheduled", m.job, m.kind)
            continue
        scheduler.add_job(
            collect_kind, "interval", minutes=max(int(conf.get(m.key) or m.default), 1),
            args=[kind], id=m.job, max_instances=1, coalesce=True,
            next_run_time=datetime.now(timezone.utc) + timedelta(seconds=m.delay),
        )
    scheduler.add_job(
        design_pass, "interval", minutes=10, id="design", max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=45),
    )
    scheduler.add_job(
        auto_translate_pass, "interval", minutes=2, id="auto_translate",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=75),
    )
    scheduler.add_job(
        plugins.gated("pain_radar", pain_pass), "interval", minutes=10, id="pain",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=150),
    )
    # 每分钟一次，不是每小时。按小时轮询时触发点跟着 worker 启动时刻走，
    # 实测是 07:11 这种钟点；用户要的是「每天八点准时」。一分钟一次的代价只是
    # 一条按日期查的 SELECT（设置本身有 15 秒缓存）。
    scheduler.add_job(
        plugins.gated("daily_report", report_pass), "interval", minutes=1, id="report",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=180),
    )
    scheduler.add_job(
        folder_digest_pass, "interval", minutes=10, id="folder_digest",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=120),
    )
    scheduler.add_job(
        pipeline_pass, "interval", minutes=5, id="pipelines",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=210),
    )
    # 节点式视频管线：定时触发和 pending 运行，每分钟一次（和 report_pass 同一个理由：要准点）。
    scheduler.add_job(
        flows_pass, "interval", minutes=1, id="flows",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=60),
    )
    # 文章存档：半小时一轮足够——条目要 120 天后才会被 prune，网络教程一天才收一次。
    scheduler.add_job(
        archive_pass, "interval", minutes=30, id="archive",
        max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=240),
    )
    scheduler.add_job(prune, "interval", hours=24, id="prune", max_instances=1, coalesce=True)
    scheduler.add_job(
        apply_schedule, "interval", minutes=1, id="apply_schedule",
        args=[scheduler], max_instances=1, coalesce=True,
    )

    # 需求雷达插件（2026-12-06）：worker 里采集 + run_agent，不再靠宿主机 codex。每分钟看一次有没有排着的、到没到点。
    from .services.demand_radar import worker_pass as demand_radar_pass
    scheduler.add_job(plugins.gated("demand_radar", demand_radar_pass), "interval", minutes=1, id="demand_radar",
                      max_instances=1, coalesce=True, next_run_time=datetime.now(timezone.utc) + timedelta(seconds=100))

    from .services.system_snapshot import write_snapshot
    scheduler.add_job(write_snapshot, 'interval', minutes=1, id='system_snapshot',
                      max_instances=1, coalesce=True,
                      next_run_time=datetime.now(timezone.utc) + timedelta(seconds=5))
    # PublishHub 日报是可选模块（开源版没有），文件不在就不排这个任务。
    if importlib.util.find_spec(f"{__package__}.services.publishhub_reports") is not None:
        scheduler.add_job(plugins.gated("publishhub", publishhub_report_pass), "interval", minutes=1, id="publishhub_report", max_instances=1,
                          coalesce=True, next_run_time=datetime.now(timezone.utc) + timedelta(seconds=15))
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
    from .services import heartbeat

    while not stopping:
        heartbeat.beat("worker", jobs=len(scheduler.get_jobs()))
        time.sleep(1)
    scheduler.shutdown(wait=True)


if __name__ == "__main__":
    main()
