"""发布队列：每一轮最多发一个「内容 × 平台」，结果写回 create_tasks.publish_results 和 publish_log。

规矩（都在设置 → 发布里改）：
- 总开关 publish_enabled 关着时什么都不发（默认关：第一次要人看着打开）；
- 只在时间窗里发（默认 07:00–23:00，北京时间）；
- 同一个号两次发布至少隔 publish_min_gap_minutes 分钟、每天最多 publish_daily_cap 条（失败的也算一次尝试，防止打爆）；
- **过期保护**：通过后排队超过 publish_stale_days 天还没发出去的，不再自动发，退回「已通过（没排）」等人再点一次；
- **只用内容主人的号**：成员的片子只能发到成员自己的号，管理员（和没有主人的老任务）用管理员的号；
- 每个平台最多试 3 次，3 次都失败就不再试（结果里写原因）；
- publish_private（测试模式）：全部按「仅自己可见」发；不支持的平台直接拒发。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...config import settings
from ...db import session_scope
from ...models import CreateTask, CreateTaskStatus, PublishLog, SocialAccount, User
from ...services import accounts as acc_svc
from ...services import runtime_settings, user_preferences
from ..browser import sessions
from .video import UPLOADERS
from .video.base import UploadResult, VideoJob

log = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Shanghai")
MAX_TRIES = 3
VIDEOS = Path(settings.data_dir) / "createhub"
# 测试模式（仅自己可见）下发不了的平台：快手、小红书的发布页没有这个选项。
# 开着测试模式就把它们当成「这一轮不发」，而不是每条都失败三次——一次失败会占掉
# 该账号 30 分钟的发布间隔，7 条排队就能把队列拖成好几天。
PRIVATE_UNSUPPORTED = ("kuaishou", "xiaohongshu")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _loads(raw: str | None, default):
    try:
        v = json.loads(raw) if raw else default
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def in_window(conf: dict, now: datetime | None = None) -> bool:
    spec = str(conf.get("publish_window") or "07:00-23:00").replace("：", ":").replace(" ", "")
    try:
        a, b = spec.split("-")
        start = datetime.strptime(a, "%H:%M").time()
        end = datetime.strptime(b, "%H:%M").time()
    except ValueError:
        return True
    t = (now or _now()).astimezone(TZ).time()
    return start <= t <= end if start <= end else (t >= start or t <= end)


def _owner_accounts(db: Session, task: CreateTask) -> list[SocialAccount]:
    return acc_svc.owner_accounts(db, task.owner_id)


def resolve_account(db: Session, conf: dict, task: CreateTask, platform: str, key: str) -> SocialAccount | None:
    mine = [a for a in _owner_accounts(db, task) if a.platform == platform and not acc_svc.is_collect_account(a)]
    if key not in ("default", "ai"):
        return next((a for a in mine if a.key == key), None)
    meta = _loads(task.meta, {})
    picked = acc_svc.route(db, conf, title=meta.get("title") or task.title, summary=(task.script or "")[:2000],
                           kind=task.kind.value, platforms=[platform], mode="ai" if key == "ai" else "default",
                           accounts=mine, owner_id=task.owner_id)
    pid = (picked.get(platform) or {}).get("id")
    return db.get(SocialAccount, pid) if pid else None


def pacing_block(db: Session, conf: dict, acc: SocialAccount) -> str | None:
    gap = int(conf.get("publish_min_gap_minutes") or 0)
    cap = int(conf.get("publish_daily_cap") or 0)
    last = db.execute(
        select(func.max(PublishLog.at)).where(PublishLog.account_id == acc.id)
    ).scalar_one_or_none()
    if gap and last and _now() - last < timedelta(minutes=gap):
        return f"{acc.platform}/{acc.key} 上次发布不到 {gap} 分钟"
    if cap:
        day_start = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        n = db.execute(
            select(func.count()).select_from(PublishLog).where(
                PublishLog.account_id == acc.id, PublishLog.at >= day_start, PublishLog.ok.is_(True))
        ).scalar_one()
        if n >= cap:
            return f"{acc.platform}/{acc.key} 今天已经发了 {n} 次（上限 {cap}）"
    return None


def expire_stale(db: Session, conf: dict) -> int:
    days = int(conf.get("publish_stale_days") or 0)
    if days <= 0:
        return 0
    cutoff = _now() - timedelta(days=days)
    n = 0
    for t in db.execute(
        select(CreateTask).where(CreateTask.publish_status == "queued", CreateTask.reviewed_at < cutoff)
    ).scalars():
        res = _loads(t.publish_results, {})
        res["_note"] = {"status": "expired", "at": _now().isoformat(),
                        "error": f"通过后排队超过 {days} 天还没发出去，不再自动发；要发就在稿件台重新点「通过」"}
        t.publish_results = json.dumps(res, ensure_ascii=False)
        t.publish_status = None
        n += 1
    return n


def _next_targets(task: CreateTask) -> list[str]:
    res = _loads(task.publish_results, {})
    return [plat for plat in _loads(task.publish_targets, {})
            if (res.get(plat) or {}).get("status") != "ok"
            and int((res.get(plat) or {}).get("tries") or 0) < MAX_TRIES]


def _finalize(task: CreateTask) -> None:
    targets = _loads(task.publish_targets, {})
    res = _loads(task.publish_results, {})
    ok = [p for p in targets if (res.get(p) or {}).get("status") in ("ok", "skipped")]
    pending = [p for p in targets if p not in ok and int((res.get(p) or {}).get("tries") or 0) < MAX_TRIES]
    if targets and len(ok) == len(targets):
        task.publish_status = "done"
        task.published_at = _now()
    elif pending:
        task.publish_status = "queued"
    else:
        task.publish_status = "partial" if ok else "failed"


def pick(db: Session, conf: dict) -> tuple[int, int, str, str] | str | None:
    """挑这一轮要发的：(任务 id, 账号 id, 平台, 账号 key)；有活但被节奏挡住返回原因字符串；没活返回 None。"""
    blocked = None
    for task in db.execute(
        select(CreateTask).where(CreateTask.publish_status == "queued", CreateTask.review_status == "approved",
                                 CreateTask.status == CreateTaskStatus.ready)
        .order_by(CreateTask.reviewed_at, CreateTask.id)
    ).scalars():
        plats = _next_targets(task)
        if not plats:
            _finalize(task)
            continue
        prefs = user_preferences.read(db, task.owner_id)
        mine_conf = user_preferences.publishing(db, conf, task.owner_id)
        if prefs.get('publish_daily_cap') == 0 or not in_window(mine_conf):
            blocked = blocked or '内容主人的发布节奏暂未开放'
            continue
        targets = _loads(task.publish_targets, {})
        for plat in plats:
            if conf.get("publish_private") and plat in PRIVATE_UNSUPPORTED:
                why = f"测试模式（仅自己可见）下不发{plat}：它的发布页没有这个选项"
                res = _loads(task.publish_results, {})
                res[plat] = {
                    "status": "skipped", "tries": MAX_TRIES,
                    "account": str(targets.get(plat) or ""),
                    "url": "", "at": _now().isoformat(), "private": True,
                    "error": "", "detail": why, "steps": [],
                }
                task.publish_results = json.dumps(res, ensure_ascii=False)
                continue
            key = str(targets.get(plat) or "default")
            acc = resolve_account(db, mine_conf, task, plat, key)
            if acc is None:
                res = _loads(task.publish_results, {})
                res[plat] = {"status": "failed", "tries": MAX_TRIES, "at": _now().isoformat(),
                             "error": f"没有能用的{plat}账号（{key}）：这条内容的主人在这个平台还没有号"}
                task.publish_results = json.dumps(res, ensure_ascii=False)
                continue
            why = pacing_block(db, mine_conf, acc)
            if why:
                blocked = blocked or why
                continue
            return task.id, acc.id, plat, acc.key
        _finalize(task)
    return blocked


async def run_pass() -> str | None:
    """跑一轮：最多发一个「内容 × 平台」。返回给日志看的一句话（没事做返回 None）。"""
    with session_scope() as db:
        conf = runtime_settings.load(db, fresh=True)
        if not conf.get("publish_enabled"):
            return None
        expired = expire_stale(db, conf)
        if not in_window(conf):
            return f"不在发布时间窗（{conf.get('publish_window')}）" + (f"；{expired} 条排队过期" if expired else "")
        got = pick(db, conf)
        if got is None or isinstance(got, str):
            return got
        tid, aid, plat, key = got
    return await _publish(tid, aid, plat, key)


async def publish_now(task_id: int, platform: str) -> str:
    """管理员点「立即发布」：这一条内容现在就发到这一个平台，不等队列、不看时间窗和间隔（人已经点头了）。

    规则照旧的：只发已通过的、用内容主人的号、测试模式（仅自己可见）照样生效、结果照样记账。
    """
    with session_scope() as db:
        task = db.get(CreateTask, task_id)
        if task is None or task.status is not CreateTaskStatus.ready or task.review_status != "approved":
            return f"#{task_id} 不是已通过的成片，不能发"
        if task.publish_status == "publishing":
            return f"#{task_id} 正在发，等它发完"
        targets = _loads(task.publish_targets, {})
        if platform not in targets:
            return f"#{task_id} 的发布目标里没有 {platform}，先在稿件台通过时勾上"
        if platform not in UPLOADERS:
            return f"不支持的平台：{platform}"
        conf = runtime_settings.load(db, fresh=True)
        acc = resolve_account(db, conf, task, platform, str(targets[platform]))
        if acc is None:
            return f"#{task_id} 在 {platform} 上没有能用的账号"
        aid, key = acc.id, acc.key
    return await _publish(task_id, aid, platform, key)


async def _publish(tid: int, aid: int, plat: str, key: str) -> str:
    """发一个「内容 × 平台」，记结果。队列和「立即发布」共用。"""
    with session_scope() as db:
        conf = runtime_settings.load(db, fresh=True)
        task = db.get(CreateTask, tid)
        acc = db.get(SocialAccount, aid)
        task.publish_status = "publishing"
        meta = _loads(task.meta, {})
        from ...services.assets import video_path
        video = video_path(VIDEOS, task.slug, task.owner_id)
        job = VideoJob(
            file=video, title=(meta.get("title") or task.title)[:80], desc=meta.get("desc") or "",
            tags=[str(t) for t in meta.get("tags") or []], private=bool(conf.get("publish_private")),
        )
        state = sessions.load_state(acc)
        headless = bool(conf.get("publish_headless"))
        tid_bili = int(conf.get("publish_bilibili_tid") or 231)
        line_bili = str(conf.get("publish_bilibili_line") or "")
    t0 = time.monotonic()
    if not video.is_file():
        result = UploadResult(False, f"成片文件不在：{video}")
    elif not state:
        result = UploadResult(False, f"{plat}/{key} 还没有登录态：先在账号页扫码登录")
    else:
        mod = UPLOADERS.get(plat)
        if mod is None:
            result = UploadResult(False, f"不支持的平台：{plat}")
        else:
            kw = {"tid": tid_bili, "line": line_bili} if plat == "bilibili" else {}
            try:
                result = await mod.upload(state, job, headless=headless, **kw)
            except Exception as exc:  # noqa: BLE001 - 上传器自己会兜，这里是最后一道
                log.exception("upload %s → %s crashed", tid, plat)
                result = UploadResult(False, f"出错：{type(exc).__name__}: {exc}")
    secs = int(time.monotonic() - t0)
    with session_scope() as db:
        task = db.get(CreateTask, tid)
        acc = db.get(SocialAccount, aid)
        res = _loads(task.publish_results, {})
        prev = res.get(plat) or {}
        res[plat] = {
            "status": "ok" if result.ok else "failed", "tries": int(prev.get("tries") or 0) + 1,
            "account": key, "url": result.url, "at": _now().isoformat(),
            "error": "" if result.ok else result.detail, "detail": result.detail,
            "private": job.private, "steps": result.log[-12:],
        }
        task.publish_results = json.dumps(res, ensure_ascii=False)
        _finalize(task)
        db.add(PublishLog(task_id=tid, account_id=aid, platform=plat, ok=result.ok, url=result.url or "",
                          detail=result.detail[:2000], seconds=secs))
        if acc is not None:
            if result.state:
                sessions.save_state(acc, result.state)
            if "登录失效" in result.detail or "重新登录" in result.detail:
                acc.logged_in = False
                acc.detail = result.detail[:2000]
                acc.checked_at = _now()
    return f"#{tid} → {plat}/{key}：{'✓ ' if result.ok else '✗ '}{result.detail}（{secs}s）"
