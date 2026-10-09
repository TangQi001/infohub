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

任务从哪来（`origin`）：star 收藏、auto 从日报自动挑、report 日报片、manual 手动排。
自动挑选（`autoselect_from_report`）是 2026-09-13 加的：用户没空逐条看、逐条收藏，
所以日报一生成就按日报里的排序自动挑几条出片，收藏只是补充。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import CreateTask, CreateTaskKind, CreateTaskStatus, Entry, Feed

# A video legitimately runs for up to ~2h; a claim older than this means the
# runner died mid-task and the slot is free again. The runner passes its own
# value so both sides can be tuned from the deployment without a code change.
DEFAULT_CLAIM_TIMEOUT = 3 * 60 * 60

logger = logging.getLogger(__name__)

# 一条任务最多被交给 agent 跑这么多次。**没有这个上限就是无限空跑**：
# enqueue_* 会把 failed 原地改回 pending，而收藏项的任何一次周期性重扫
# 都会触发它，于是同一条任务反复烧付费会话。2026-09-09 实测：一条
# material 任务跑了三轮、每轮 3-4 小时，三次都停在 SCRIPT_LOCKED。
#
# 用满之后这一行保留 error 不再复活，要重试就把 attempts 清零——
# 那是人看过日志、改过东西之后的动作，不该由一次扫描替人做主。
MAX_ATTEMPTS = 3

# 上传线认识的平台。设置里每个平台一个开关（createhub_upload_<平台>）。
UPLOAD_PLATFORMS = ("douyin", "bilibili", "kuaishou", "xiaohongshu")

# 教程库索引（2026-09-16 加）。宿主机上的工作台助手（ops/ops_runner.py）和出片调度用
# pipeline/content-factory/tutorial-library.mjs 刷新一份，写进只读挂给容器的
# createhub/_status/——和系统总览的 system.json 同一个位置、同一个道理：容器跑不了 Node 脚本。
TUTORIAL_LIBRARY = Path(settings.data_dir) / "createhub" / "_status" / "tutorials.json"


def _revive(task: CreateTask) -> bool:
    """把失败任务放回队列；额度用完则拒绝，并保住现场的 error。"""
    if (task.attempts or 0) >= MAX_ATTEMPTS:
        return False
    task.status = CreateTaskStatus.pending
    task.error = None
    task.requested_at = _now()
    return True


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


def enqueue_material(db: Session, entry: Entry, origin: str = "star") -> tuple[CreateTask, bool]:
    """Queue (or re-queue) one entry as source material. Returns (task, created).

    `origin` 只在新建时记下：一条先被自动挑中、后来又被人收藏的，仍算自动挑的额度。
    """
    task = db.execute(
        select(CreateTask).where(
            CreateTask.kind == CreateTaskKind.material, CreateTask.entry_id == entry.id
        )
    ).scalar_one_or_none()
    if task is not None:
        if task.status == CreateTaskStatus.failed:
            return task, _revive(task)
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
        origin=origin,
    )
    db.add(task)
    db.flush()
    return task, True


def enqueue_daily(db: Session, day: date, origin: str = "report") -> tuple[CreateTask, bool]:
    """Queue (or re-queue) one day's report as a video. Returns (task, created)."""
    task = db.execute(
        select(CreateTask).where(
            CreateTask.kind == CreateTaskKind.daily, CreateTask.report_date == day
        )
    ).scalar_one_or_none()
    if task is not None:
        if task.status == CreateTaskStatus.failed:
            return task, _revive(task)
        return task, False

    task = CreateTask(
        kind=CreateTaskKind.daily,
        status=CreateTaskStatus.pending,
        report_date=day,
        slug=slug_for_daily(day),
        title=f"每日日报 {day.isoformat()}",
        source="InfoHub 每日日报",
        origin=origin,
    )
    db.add(task)
    db.flush()
    return task, True


def slug_for_tutorial(key: str) -> str:
    """`wb-tutorial-<key>`。key 由教程库按「来源目录 + 小节标题」算出，素材库更新后不变。"""
    return f"wb-tutorial-{key}"


def load_tutorial_library() -> list[dict]:
    """教程库索引里的单元，按出片顺序。索引不在或坏了就当空的：排不出教程片，不影响别的。

    **但要在日志里说一声。** 2026-09-16 worker 容器漏挂了 createhub 目录，这里静默返回空，
    教程片一条都没排，而日志里 tutorial_pass 每 5 分钟报一次「执行成功」——
    查了半天才发现是挂载，不是逻辑。
    """
    try:
        data = json.loads(TUTORIAL_LIBRARY.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("教程库索引读不到（%s）：%s。这一轮排不了教程片。", TUTORIAL_LIBRARY, exc)
        return []
    items = data.get("items") if isinstance(data, dict) else None
    return [
        item
        for item in (items or [])
        if isinstance(item, dict) and re.fullmatch(r"[a-f0-9]{6,16}", str(item.get("key") or ""))
    ]


def enqueue_tutorial(db: Session, item: dict, origin: str = "auto") -> tuple[CreateTask, bool]:
    """Queue (or re-queue) one tutorial-library section as a video. Returns (task, created)."""
    slug = slug_for_tutorial(str(item["key"]))
    task = db.execute(select(CreateTask).where(CreateTask.slug == slug)).scalar_one_or_none()
    if task is not None:
        if task.status == CreateTaskStatus.failed:
            return task, _revive(task)
        return task, False

    task = CreateTask(
        kind=CreateTaskKind.tutorial,
        status=CreateTaskStatus.pending,
        slug=slug,
        title=str(item.get("title") or "(无标题教程)")[:600],
        source=str(item.get("source") or "WorkBuddy 教程库")[:200],
        url=str(item["url"])[:2000] if item.get("url") else None,
        # 内容工厂按 key 回教程库取正文和图；其余几项只是给人看的。
        extra=json.dumps(
            # draft / topic / topic_text / doc：视频管线「教程选题池」排的稿子或题（pipeline/content-factory/tutorial-write.mjs 认）。
            {k: item.get(k) for k in ("key", "part", "chapter", "section", "images", "chars",
                                      "draft", "topic", "topic_text", "doc") if item.get(k) is not None},
            ensure_ascii=False,
        ),
        origin=origin,
    )
    db.add(task)
    db.flush()
    return task, True


def slug_for_upload(upload_id: str) -> str:
    """`upload-<素材包 id>`。一个素材包一条任务，重做同一包沿用同一个 slug。"""
    return f"upload-{upload_id}"


def enqueue_upload(
    db: Session, upload_id: str, title: str, origin: str = "manual", owner_id: int | None = None
) -> tuple[CreateTask, bool]:
    """Queue (or re-queue) one uploaded pack as a video. Returns (task, created).

    素材本身留在 uploads/<id>/ 里，任务只记 id：出片时 beatreel 引擎按 id 去取文字和图片。
    owner_id：谁排的（多用户）；素材包是谁的，任务就是谁的。
    """
    slug = slug_for_upload(upload_id)
    task = db.execute(select(CreateTask).where(CreateTask.slug == slug)).scalar_one_or_none()
    if task is not None:
        if task.status == CreateTaskStatus.failed:
            return task, _revive(task)
        return task, False
    task = CreateTask(
        owner_id=owner_id,
        kind=CreateTaskKind.upload,
        status=CreateTaskStatus.pending,
        slug=slug,
        title=(title or "(未命名素材包)")[:600],
        source="工作台上传",
        extra=json.dumps({"upload_id": upload_id}, ensure_ascii=False),
        origin=origin,
    )
    db.add(task)
    db.flush()
    return task, True


def slug_for_file(root: str, path: str) -> str:
    """`file-<root>-<sha1(路径)前 12 位>`。同一个文件/文件夹一条任务，重做沿用同一个 slug。"""
    digest = hashlib.sha1(f"{root}:{path}".encode("utf-8")).hexdigest()[:12]
    return f"file-{root}-{digest}"


def enqueue_file(
    db: Session, root: str, path: str, title: str, brief: str = "", origin: str = "manual", source: str = "文件"
) -> tuple[CreateTask, bool]:
    """Queue (or re-queue) one file / folder from the workbench 文件 page. Returns (task, created).

    文件不复制：任务只记「哪个根目录下的哪个路径」，出片时 beatreel 引擎在宿主机上按
    pipeline/paths.mjs 的同一张根目录表去读（容器里是只读挂载，宿主机上是原路径）。
    """
    slug = slug_for_file(root, path)
    task = db.execute(select(CreateTask).where(CreateTask.slug == slug)).scalar_one_or_none()
    if task is not None:
        if task.status == CreateTaskStatus.failed:
            return task, _revive(task)
        return task, False
    task = CreateTask(
        kind=CreateTaskKind.file,
        status=CreateTaskStatus.pending,
        slug=slug,
        title=(title or path.rsplit("/", 1)[-1] or "(未命名)")[:600],
        source=source[:200],
        extra=json.dumps({"root": root, "path": path, "brief": brief}, ensure_ascii=False),
        origin=origin,
    )
    db.add(task)
    db.flush()
    return task, True


def enqueue_files(
    db: Session, items: list[dict], title: str, brief: str = "", origin: str = "manual", source: str = "素材"
) -> tuple[CreateTask, bool]:
    """选中的几项（文件 / 文件夹，可以跨根目录）加一句提示词，做成**一条**视频。Returns (task, created).

    和 enqueue_file 的区别：slug 把提示词也算进去——同一批素材换个说法再做一条是常事，
    不能因为「这几个文件做过了」就挡回去。一模一样的素材加一模一样的提示词才算同一条。
    """
    norm = [{"root": i["root"], "path": i["path"]} for i in items]
    key = json.dumps({"items": norm, "brief": brief.strip()}, ensure_ascii=False, sort_keys=True)
    slug = f"assets-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:14]}"
    task = db.execute(select(CreateTask).where(CreateTask.slug == slug)).scalar_one_or_none()
    if task is not None:
        if task.status == CreateTaskStatus.failed:
            return task, _revive(task)
        return task, False
    task = CreateTask(
        kind=CreateTaskKind.file,
        status=CreateTaskStatus.pending,
        slug=slug,
        title=(title or "(未命名)")[:600],
        source=source[:200],
        extra=json.dumps({"items": norm, "brief": brief}, ensure_ascii=False),
        origin=origin,
    )
    db.add(task)
    db.flush()
    return task, True


def tutorial_pass(db: Session, conf: dict, tz) -> list[CreateTask]:
    """到日报的钟点之后，把今天的教程片补够「每天几条」。返回这次新排进队列的任务。

    按教程库的顺序往下取，出过的、排着的、失败过的都跳过——失败的要人看过再重试，不自动复活。
    额度按「今天自动排的」算：人手动排的不占，一天里轮询多少次也不会超。
    """
    if not conf.get("createhub_tutorial_enabled"):
        return []
    per_day = max(int(conf.get("createhub_tutorial_per_day") or 0), 0)
    if per_day == 0:
        return []
    now_local = datetime.now(tz)
    if now_local.hour < int(conf.get("report_hour") or 8):
        return []

    midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    queued_today = db.scalar(
        select(func.count(CreateTask.id)).where(
            CreateTask.kind == CreateTaskKind.tutorial,
            CreateTask.origin == "auto",
            CreateTask.requested_at >= midnight,
        )
    ) or 0
    room = per_day - queued_today
    if room <= 0:
        return []

    library = load_tutorial_library()
    if not library:
        return []
    taken = set(
        db.execute(select(CreateTask.slug).where(CreateTask.kind == CreateTaskKind.tutorial)).scalars()
    )
    picked: list[CreateTask] = []
    for item in library:
        if len(picked) >= room:
            break
        if slug_for_tutorial(str(item["key"])) in taken:
            continue
        task, created = enqueue_tutorial(db, item, origin="auto")
        if created:
            picked.append(task)
    return picked


def _report_items(payload: dict) -> list[dict]:
    """日报里带 entry_id 的条目，按日报自己的顺序，同一条只留第一次出现。

    顺序就是排名：日报提示词要求分类按重要程度排，条目在分类里也有先后。
    """
    out: list[dict] = []
    seen: set[int] = set()
    for section in payload.get("sections") or []:
        for item in section.get("items") or []:
            entry_id = item.get("entry_id")
            if isinstance(entry_id, int) and entry_id not in seen:
                seen.add(entry_id)
                out.append(item)
    return out


def autoselect_from_report(db: Session, payload: dict, conf: dict) -> list[CreateTask]:
    """从一份日报里自动挑几条，各自排成素材视频。返回这次新排进队列的任务。

    不另起一套打分：日报本身就是模型对当天条目的一次挑选和排序，而且每条都带
    entry_id。所以按日报顺序往下取，跳过排除词、没有原文链接、已经在队列里的，
    取满为止。值不值得做还有第二道判断——写稿时 pi 按写作规范再判一次，撑不起
    一条片子的会退回（任务记成失败，原因写明「没做」）。

    额度按「这一份日报」算：同一天的日报被重新生成、结果再提交一次时，已经为它
    自动挑过的要先扣掉，否则每重新生成一次就多排 N 条。
    """
    per_report = max(int(conf.get("createhub_autoselect_per_day") or 0), 0)
    items = _report_items(payload)
    if per_report == 0 or not items:
        return []

    ids = [item["entry_id"] for item in items]
    already = db.scalar(
        select(func.count(CreateTask.id)).where(
            CreateTask.kind == CreateTaskKind.material,
            CreateTask.origin == "auto",
            CreateTask.entry_id.in_(ids),
        )
    ) or 0
    room = per_report - already
    if room <= 0:
        return []

    exclude = [
        word.strip().lower()
        for word in str(conf.get("createhub_autoselect_exclude") or "").replace("，", ",").split(",")
        if word.strip()
    ]

    picked: list[CreateTask] = []
    for item in items:
        if len(picked) >= room:
            break
        haystack = " ".join(str(item.get(k) or "") for k in ("title", "source", "note")).lower()
        if any(word in haystack for word in exclude):
            continue
        entry = db.get(Entry, item["entry_id"])
        # 被清理掉的条目、或者没有原文链接的（写稿第一步就是抓原文），都不挑。
        if entry is None or not entry.url:
            continue
        task, created = enqueue_material(db, entry, origin="auto")
        if created:
            picked.append(task)
    return picked


def job_options(conf: dict, kind: CreateTaskKind | None = None) -> dict:
    """认领时随任务一起交给 runner 的开关。

    在认领这一刻取值，不在出片结束时再问一遍：一条片子要跑几十分钟，中途改了设置，
    这一条按开跑时的算、下一条按新的算——行为可预期，也不用让宿主机脚本再去调设置接口。

    教程片两处不一样：不截网页（画面就是教程自带的截图）；自动上传要总开关和教程片开关都开着
    （素材是别人写的教程，默认出完停在待确认等人看）。
    """
    tutorial = kind is CreateTaskKind.tutorial
    auto_upload = bool(conf.get("createhub_auto_upload", False))
    if tutorial:
        auto_upload = auto_upload and bool(conf.get("createhub_tutorial_auto_upload", False))
    engine = str(conf.get("createhub_engine") or "legacy")
    if kind in (CreateTaskKind.upload, CreateTaskKind.file):
        # 素材包和文件只有 beatreel 会做（老引擎的写稿提示词只认新闻、日报和教程库）。
        engine = "beatreel"
    return {
        "screenshots": False if tutorial else bool(conf.get("createhub_screenshots", True)),
        "auto_upload": auto_upload,
        "upload_platforms": [p for p in UPLOAD_PLATFORMS if conf.get(f"createhub_upload_{p}")],
        "engine": engine,
        "beatreel_template": str(conf.get("createhub_beatreel_template") or "auto").strip() or "auto",
        "beatreel_aspect": str(conf.get("createhub_beatreel_aspect") or ""),
    }


# 管线任务的快照里认的键（docs/flows.md）。别的键不往 runner 那边传，免得一行坏数据带进奇怪的开关。
TASK_OPTION_KEYS = (
    "screenshots", "auto_upload", "upload_platforms", "engine", "beatreel_template", "beatreel_aspect",
    "brief", "accounts", "pipeline_id", "models",
)
# options.models 里认的键（视频管线「视频生成」节点的模型，2026-10-08）：值只是模型名 / 音色名。
TASK_MODEL_KEYS = ("write", "render", "image", "beatreel_llm", "beatreel_image", "beatreel_voice")


def options_for_task(conf: dict, task: CreateTask, *, member: bool = False) -> dict:
    """认领时交给 runner 的 options：全局 job_options，任务自己有快照（视频管线排的）就盖在上面。

    快照里没写的键（管线的出片引擎选「跟设置走」、模板和画面方向留空）照旧按认领这一刻的设置。
    素材包和文件只有 beatreel 做得了，快照里写了老引擎也改回 beatreel。

    member=True（成员排的任务，2026-10-09）：成片只给他下载，**绝不**自动发到管理员的自媒体号上——
    自动上传关掉、平台和账号清空，不管全局设置开没开。
    """
    out = job_options(conf, task.kind)
    raw = getattr(task, "options", None)
    if raw:
        try:
            snap = json.loads(raw)
        except ValueError:
            snap = None
        if isinstance(snap, dict):
            out.update({k: v for k, v in snap.items() if k in TASK_OPTION_KEYS})
            models = out.pop("models", None)
            if isinstance(models, dict):
                models = {k: v.strip() for k, v in models.items() if k in TASK_MODEL_KEYS and isinstance(v, str) and v.strip()}
                if models:
                    out["models"] = models
    if task.kind in (CreateTaskKind.upload, CreateTaskKind.file):
        out["engine"] = "beatreel"
    if member:
        out["auto_upload"] = False
        out["upload_platforms"] = []
        out["accounts"] = []
    return out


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
    task.attempts = (task.attempts or 0) + 1
    return task
