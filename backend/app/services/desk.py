"""稿件台（M6，2026-10-09，docs/modules.md「M6 规格」）。

一条内容 = create_tasks 的一行：出片（status）→ 成稿（script、meta）→ 审核（review_status）→ 发布（publish_*）。
原来这几步散在 factory 目录的 index.md 里、由宿主机上的 watch.mjs 推着走；现在全在数据库里，网页直接改。

这里放规则；接口在 api/desk.py。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import CreateTask, CreateTaskStatus, User
from . import runtime_settings
from .accounts import KEY_RE
from .createhub import UPLOAD_PLATFORMS

logger = logging.getLogger(__name__)

REVIEW_STATES = ("review", "approved", "rejected", "archived")
FACTORY = Path(settings.data_dir) / "factory"
MIGRATE_FLAG = "createhub_desk_migrated"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        v = json.loads(raw)
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def owned_by_member(db: Session, task: CreateTask) -> bool:
    """成员排的任务。排它的人后来被删了也照成员算：拿不准的时候宁可不发。"""
    if task.owner_id is None:
        return False
    owner = db.get(User, task.owner_id)
    return owner is None or owner.role != "admin"


def clean_targets(raw: object) -> dict[str, str]:
    """{平台: 账号key}，只留认识的平台和合法的 key（"default" / "ai" 也是合法 key）。"""
    if not isinstance(raw, dict):
        return {}
    return {
        p: k for p, k in raw.items()
        if p in UPLOAD_PLATFORMS and isinstance(k, str) and KEY_RE.fullmatch(k)
    }


def clean_meta(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for k in ("title", "title_short", "desc", "engine_job"):
        if isinstance(raw.get(k), str) and raw[k].strip():
            out[k] = raw[k].strip()[:2000]
    tags = raw.get("tags")
    if isinstance(tags, list):
        out["tags"] = [str(t).strip().lstrip("#")[:40] for t in tags if str(t).strip()][:20]
    uns = raw.get("unsourced")
    if isinstance(uns, list):
        out["unsourced"] = [int(x) for x in uns if isinstance(x, int) or str(x).isdigit()][:50]
    return out


# ------------------------------------------------------------------ 出片完成
def on_rendered(db: Session, task: CreateTask, *, script: str | None, meta: dict | None) -> None:
    """runner 回传成片时调用（任务已经是 ready）。决定进「待确认」还是直接「通过 + 排发布」。

    管线快照里 auto_upload=true（确认节点选自动、并且有发布目标）→ approved + queued；否则 review。
    成员的任务一律 review、没有发布目标：按用户的账号（M7）之前，成员的片子不发到任何地方。
    """
    if script is not None:
        task.script = script[:200_000]
    if meta is not None:
        task.meta = json.dumps(clean_meta(meta), ensure_ascii=False)
    opts = loads(task.options, {})
    if not opts:
        # 不是管线排的：按认领那一刻的全局设置（和 runner 拿到的是同一份规则）。
        from .createhub import job_options

        opts = job_options(runtime_settings.load(db), task.kind)
    targets = clean_targets(opts.get("accounts")) or {p: "default" for p in opts.get("upload_platforms") or [] if p in UPLOAD_PLATFORMS}
    member = owned_by_member(db, task)
    task.reviewed_at = None
    task.reviewed_by = None
    task.publish_results = None
    task.published_at = None
    if opts.get("auto_upload") and targets and not member:
        task.review_status = "approved"
        task.reviewed_at = _now()
        task.publish_targets = json.dumps(targets, ensure_ascii=False)
        task.publish_status = "queued"
    else:
        task.review_status = "review"
        task.publish_targets = None if member else (json.dumps(targets, ensure_ascii=False) if targets else None)
        task.publish_status = None


# ------------------------------------------------------------------ 人点的
class DeskError(ValueError):
    """不能这么改（状态不对、目标不合法……）。接口转成 409/400。"""


def approve(db: Session, task: CreateTask, *, by: int | None, targets: dict | None, publish: bool) -> None:
    if task.status is not CreateTaskStatus.ready or task.review_status not in ("review", "rejected", "approved"):
        raise DeskError("只有出好片、还没发布的稿件能通过")
    if task.publish_status in ("publishing", "done", "partial"):
        raise DeskError("已经在发或发过了，不能再改")
    clean = clean_targets(targets) if targets is not None else clean_targets(loads(task.publish_targets, {}))
    # 成员的片子只会发到成员自己的号：发布队列按内容的主人选号（modules/publish/queue._owner_accounts），
    # 填了别人的号 key 也选不到，结果里写「没有能用的账号」。
    task.review_status = "approved"
    task.reviewed_at = _now()
    task.reviewed_by = by
    task.publish_targets = json.dumps(clean, ensure_ascii=False) if clean else None
    task.publish_status = "queued" if (publish and clean) else None
    res = loads(task.publish_results, {})
    if res.pop("_note", None) is not None:  # 上次排队过期的说明，重新通过就作废
        task.publish_results = json.dumps(res, ensure_ascii=False) if res else None


def republish(task: CreateTask) -> None:
    """发布失败（或只发出去一部分）的，把没发出去的平台清零重试次数、重新排进队列。发出去的不动。"""
    if task.publish_status not in ("failed", "partial"):
        raise DeskError("只有发布失败的才能重新发")
    res = loads(task.publish_results, {})
    res.pop("_note", None)
    for plat, r in list(res.items()):
        if isinstance(r, dict) and r.get("status") != "ok":
            res[plat] = {**r, "tries": 0, "status": "queued", "error": ""}
    task.publish_results = json.dumps(res, ensure_ascii=False)
    task.publish_status = "queued"
    # 排队过期按 reviewed_at 算（modules/publish/queue.expire_stale）：重新发布从现在重新计时。
    task.reviewed_at = _now()


def reject(db: Session, task: CreateTask, *, by: int | None) -> None:
    if task.status is not CreateTaskStatus.ready:
        raise DeskError("只有出好片的稿件能退回")
    if task.publish_status in ("publishing", "done", "partial"):
        raise DeskError("已经在发或发过了，不能退回")
    task.review_status = "rejected"
    task.reviewed_at = _now()
    task.reviewed_by = by
    task.publish_status = None


def back_to_review(task: CreateTask) -> None:
    if task.publish_status in ("publishing", "done", "partial"):
        raise DeskError("已经在发或发过了，不能撤回")
    task.review_status = "review"
    task.reviewed_at = None
    task.reviewed_by = None
    task.publish_status = None


def redo(task: CreateTask, *, note: str = "") -> None:
    """重新出片：放回队列，审核和发布状态清空。附的要求叠进管线快照的 brief（出片适配器会读）。"""
    if task.status in (CreateTaskStatus.pending, CreateTaskStatus.running):
        raise DeskError("已经在排队或出片中")
    if task.publish_status in ("publishing", "done", "partial"):
        raise DeskError("已经发过的稿件不能重做（重做会换掉已发出去的片子对应的记录）")
    note = (note or "").strip()[:1000]
    if note:
        opts = loads(task.options, {})
        brief = str(opts.get("brief") or "").strip()
        opts["brief"] = f"{brief}\n重做要求：{note}".strip()
        task.options = json.dumps(opts, ensure_ascii=False)
    task.status = CreateTaskStatus.pending
    task.error = None
    task.requested_at = _now()
    task.started_at = None
    task.finished_at = None
    task.review_status = None
    task.reviewed_at = None
    task.reviewed_by = None
    task.publish_status = None
    task.publish_results = None


def update_meta(task: CreateTask, patch: dict) -> None:
    """改发布用的标题、简介、话题。不重新出片。"""
    if task.publish_status in ("publishing", "done", "partial"):
        raise DeskError("已经在发或发过了，改了也不会生效")
    meta = loads(task.meta, {})
    meta.update({k: v for k, v in patch.items() if k in ("title", "title_short", "desc", "tags")})
    task.meta = json.dumps(clean_meta(meta), ensure_ascii=False)


# ------------------------------------------------------------------ 输出
def out(task: CreateTask, *, member: bool, owner_name: str | None = None, full: bool = False) -> dict:
    meta = loads(task.meta, {})
    d: dict[str, Any] = {
        "id": task.id,
        "kind": task.kind.value,
        "status": task.status.value,
        "title": meta.get("title") or task.title,
        "source_title": task.title,
        "source": task.source,
        "url": task.url,
        "origin": task.origin,
        "owner_id": task.owner_id,
        "owner": owner_name,
        "review_status": task.review_status,
        "publish_status": task.publish_status,
        "publish_targets": loads(task.publish_targets, {}),
        "publish_results": loads(task.publish_results, {}),
        "has_video": task.status is CreateTaskStatus.ready and bool(task.video_path),
        "duration_seconds": task.duration_seconds,
        "error": task.error,
        "requested_at": task.requested_at,
        "finished_at": task.finished_at,
        "reviewed_at": task.reviewed_at,
        "published_at": task.published_at,
        "tags": meta.get("tags") or [],
        "desc": meta.get("desc") or "",
        "unsourced": meta.get("unsourced") or [],
    }
    if not member:
        d["model"] = task.model
    if full:
        d["script"] = task.script or ""
        d["title_short"] = meta.get("title_short") or ""
        opts = loads(task.options, {})
        d["brief"] = opts.get("brief") or ""
        d["pipeline_id"] = task.pipeline_id
    return d


# ------------------------------------------------------------------ 迁移老目录
_FM = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.S)


def _frontmatter(text: str) -> tuple[dict[str, str], str]:
    m = _FM.match(text)
    if not m:
        return {}, text
    fm: dict[str, str] = {}
    for line in m.group(1).split("\n"):
        k, sep, v = line.partition(":")
        if sep and k.strip() and not k.startswith("#"):
            fm[k.strip()] = re.sub(r"\s+#.*$", "", v).strip()
    return fm, m.group(2)


def _list(v: str) -> list[str]:
    return [x.strip() for x in v.strip("[]").split(",") if x.strip()]


def migrate(db: Session) -> int | None:
    """把老的 factory 目录（3-待确认 / 4-待发布 / 5-已发布）按 slug 抄进任务表。只跑一次；调用方提交。

    迁来的一律不排发布（publish_status 空）：停发期间堆在 4-待发布 的旧片子不该在 M7 上线那天一口气发出去。
    没对上目录的老成片记成 archived（什么都不做，稿件台的「全部」里还看得到）。
    """
    conf = runtime_settings.load(db, fresh=True)
    if conf.get(MIGRATE_FLAG):
        return None
    tasks = {t.slug: t for t in db.execute(select(CreateTask)).scalars()}
    seen: set[str] = set()
    n = 0
    stage_review = {"3-待确认": None, "4-待发布": "approved", "5-已发布": "approved"}
    for stage, forced in stage_review.items():
        sdir = FACTORY / stage
        if not sdir.is_dir():
            continue
        for d in sdir.iterdir():
            task = tasks.get(d.name)
            if task is None or not d.is_dir() or task.review_status is not None:
                continue
            try:
                fm, body = _frontmatter((d / "index.md").read_text(encoding="utf-8"))
            except OSError:
                fm, body = {}, ""
            plan = {}
            try:
                plan = json.loads((d / "video" / "beat-plan.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            st = fm.get("status") or ""
            task.script = body.strip()[:200_000] or task.script
            task.meta = json.dumps(clean_meta({
                "title": fm.get("title"), "title_short": plan.get("titleShort"),
                "desc": plan.get("desc"), "tags": plan.get("tags"), "engine_job": fm.get("beatreel任务"),
            }), ensure_ascii=False)
            if forced:
                task.review_status = forced
            else:
                task.review_status = "approved" if st == "approved" else "review"
            plats = [p for p in _list(fm.get("上传平台", "")) if p in UPLOAD_PLATFORMS]
            accs = dict(pair.split("=", 1) for pair in fm.get("上传账号", "").split(";") if "=" in pair)
            targets = clean_targets({p: accs.get(p, "default") for p in plats})
            task.publish_targets = json.dumps(targets, ensure_ascii=False) if targets else None
            task.publish_status = "done" if stage == "5-已发布" else None
            seen.add(d.name)
            n += 1
    for slug, task in tasks.items():
        if slug not in seen and task.review_status is None and task.status is CreateTaskStatus.ready:
            task.review_status = "archived"
    db.flush()
    runtime_settings.save(db, {MIGRATE_FLAG: True})
    return n
