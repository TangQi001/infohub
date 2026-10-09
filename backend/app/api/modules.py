"""模块页（2026-10-10）：登记表（app/modules/__init__.py）+ 每个模块现在的状态。

状态是现场查的，不缓存：几条 count 查询加几个心跳文件，管理员开这一页时才跑。
state：ok 正常 / warn 能用但有要注意的 / off 关着或没配 / down 进程没在跑。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AIProvider, AIUsage, ArticlePost, CreateTask, CreateTaskStatus, Feed, FeedKind, PublishLog, SocialAccount, User, VideoPipeline
from ..modules import STAGES, all_modules
from ..services import heartbeat, runtime_settings

router = APIRouter(prefix="/modules")

# 心跳超过这么久没更新就算进程没在跑（各进程写心跳的间隔是 5~20 秒，助手空闲时 5 秒问一次活）。
STALE = {"worker": 120, "browser": 120, "ops_runner": 180, "create_runner": 300}
FEED_KINDS = {
    "collect.feeds": (FeedKind.rss, FeedKind.github_trending, FeedKind.hackernews, FeedKind.reddit, FeedKind.v2ex,
                      FeedKind.epwk, FeedKind.telegram, FeedKind.douyin_hot, FeedKind.xhs_hot_60s, FeedKind.push),
    "collect.x": (FeedKind.twitter, FeedKind.x_search),
    "collect.social": (FeedKind.xhs_search, FeedKind.social_search),
}


def _proc(name: str) -> tuple[str, str]:
    hb = heartbeat.read(name)
    if hb is None:
        return "down", "没收到过心跳"
    if hb["age"] > STALE.get(name, 180):
        return "down", f"{_ago(hb['age'])}前最后一次心跳"
    return "ok", f"在跑（{_ago(hb['age'])}前）"


def _ago(sec: int) -> str:
    if sec < 90:
        return f"{sec} 秒"
    if sec < 5400:
        return f"{sec // 60} 分钟"
    if sec < 172800:
        return f"{sec // 3600} 小时"
    return f"{sec // 86400} 天"


def _feeds(db: Session, kinds) -> tuple[str, str]:
    active = db.scalar(select(func.count()).where(Feed.kind.in_(kinds), Feed.is_active.is_(True))) or 0
    broken = db.scalar(select(func.count()).where(Feed.kind.in_(kinds), Feed.is_active.is_(True), Feed.error_count >= 3)) or 0
    if not active:
        return "off", "没有开着的源"
    if broken:
        return "warn", f"{active} 个源开着，{broken} 个连续出错"
    return "ok", f"{active} 个源开着"


def _status(db: Session, mid: str, conf: dict) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    if mid in FEED_KINDS:
        state, text = _feeds(db, FEED_KINDS[mid])
        proc = "browser" if mid == "collect.social" else "worker"
        p_state, _ = _proc(proc)
        return ("down", f"{proc} 没在跑") if p_state == "down" and state != "off" else (state, text)
    if mid == "collect.uploads":
        return "ok", "随时可传"
    if mid == "process.ai":
        n = db.scalar(select(func.count()).where(AIProvider.enabled.is_(True))) or 0
        if not n:
            return "off", "还没有可用的 AI 供应商"
        day = db.execute(select(func.count(), func.sum(AIUsage.input_tokens + AIUsage.output_tokens))
                         .where(AIUsage.created_at >= now - timedelta(hours=24))).one()
        bad = db.scalar(select(func.count()).where(AIUsage.created_at >= now - timedelta(hours=24), AIUsage.ok.is_(False))) or 0
        text = f"{n} 家供应商，24 小时 {day[0] or 0} 次调用、{(day[1] or 0) // 1000}k tokens"
        return ("warn", text + f"，{bad} 次失败") if bad and bad * 3 >= (day[0] or 0) else ("ok", text)
    if mid == "process.digest":
        return ("ok", "日报开着") if conf.get("report_enabled") else ("off", "日报关着")
    if mid == "make.pipelines":
        n = db.scalar(select(func.count()).where(VideoPipeline.enabled.is_(True))) or 0
        return ("ok", f"{n} 条管线开着") if n else ("off", "没有开着的管线")
    if mid == "make.beatreel":
        state, text = _proc("create_runner")
        running = db.scalar(select(func.count()).where(CreateTask.status == CreateTaskStatus.running)) or 0
        pending = db.scalar(select(func.count()).where(CreateTask.status == CreateTaskStatus.pending)) or 0
        if state == "down" and running:
            state, text = "ok", "正在出片（出片时不来领新活，心跳停着是正常的）"
        return state, f"出片助手{text}；{running} 条在出、{pending} 条排队"
    if mid == "make.desk":
        n = db.scalar(select(func.count()).where(CreateTask.status == CreateTaskStatus.ready, CreateTask.review_status == "review")) or 0
        return "ok", f"{n} 条待确认"
    if mid == "publish.sessions":
        state, text = _proc("browser")
        total = db.scalar(select(func.count(SocialAccount.id))) or 0
        live = db.scalar(select(func.count()).where(SocialAccount.logged_in.is_(True))) or 0
        dead = db.scalar(select(func.count()).where(SocialAccount.logged_in.is_(False))) or 0
        text = f"browser 容器{text}；{total} 个号，{live} 个在线" + (f"、{dead} 个掉线" if dead else "")
        return (state if state == "down" else ("warn" if dead else "ok")), text
    if mid == "publish.video":
        b_state, _ = _proc("browser")
        queued = db.scalar(select(func.count()).where(CreateTask.publish_status == "queued")) or 0
        ok24 = db.scalar(select(func.count()).where(PublishLog.at >= now - timedelta(hours=24), PublishLog.ok.is_(True))) or 0
        bad24 = db.scalar(select(func.count()).where(PublishLog.at >= now - timedelta(hours=24), PublishLog.ok.is_(False))) or 0
        text = f"{queued} 条排队；24 小时发出 {ok24} 次" + (f"、失败 {bad24} 次" if bad24 else "")
        if not conf.get("publish_enabled"):
            return "off", "发布队列关着；" + text
        if b_state == "down":
            return "down", "browser 容器没在跑；" + text
        mode = "（测试模式：仅自己可见）" if conf.get("publish_private", True) else ""
        return ("warn" if bad24 else "ok"), text + mode
    if mid == "publish.articles":
        pending = db.scalar(select(func.count()).where(ArticlePost.status.in_(["pending", "running"]))) or 0
        b_state, _ = _proc("browser")
        return ("down", "browser 容器没在跑") if b_state == "down" else ("ok", f"{pending} 篇在排队")
    if mid == "platform.auth":
        users = db.scalar(select(func.count(User.id))) or 0
        return "ok", f"{users} 个用户"
    if mid == "platform.ops":
        return _proc("ops_runner")
    return "ok", ""


@router.get("")
def list_modules(db: Session = Depends(get_db)) -> dict:
    conf = runtime_settings.load(db)
    out = []
    for m in all_modules():
        try:
            m["state"], m["status"] = _status(db, m["id"], conf)
        except Exception as exc:  # noqa: BLE001 - 一个模块查不出来不该拖垮整页
            m["state"], m["status"] = "warn", f"状态查不出来：{exc}"
        out.append(m)
    procs = {n: heartbeat.read(n) for n in STALE}
    return {"stages": [{"id": k, "label": v} for k, v in STAGES.items()], "modules": out, "processes": procs}
