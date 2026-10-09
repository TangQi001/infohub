"""CreateHub 工作台：素材库、上传、稿件台、出片引擎、宿主机助手。

2026-10-03 起产线的代码和数据都收进了 InfoHub（代码在仓库 pipeline/，数据在 INFOHUB_STORE 下），
这里是它们在网页上的入口。容器和宿主机的分工和日报、出片一样：

* **读**：容器只读挂载 factory/（内容工厂五个阶段）、library/（教程素材），直接读给网页看。
* **写**：只有 uploads/ 是可写挂载——网页上传的素材包落在这里。
* **要宿主机动手的**（改内容工厂里的状态、刷新素材库索引、搜一次网络教程、拉 beatreel 模板、
  改 beatreel 用的模型）：
  记一行 ops_requests，宿主机上的工作台助手（ops/ops_runner.py）认领、做完、回写结果。
  动作只有 OPS_ACTIONS 里这几种，请求是数据，不是命令行。

任何来自请求的路径片段都过一遍 _safe_name / _inside，不让 ../ 之类的东西碰到文件系统。
"""
from __future__ import annotations

import json
import re
import secrets
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import AssetGroup, AssetGroupItem, CreateTask, CreateTaskKind, CreateTaskStatus, OpsRequest, User
from ..services import createhub, llm, runtime_settings
from ..services.file_roots import FILE_ROOTS, FILE_SKIP
from .auth import principal_of
from .routes import check_video_quota

router = APIRouter(prefix="/workbench")

DATA = Path(settings.data_dir)
FACTORY = DATA / "factory"
LIBRARY = DATA / "library"
UPLOADS = DATA / "uploads"
STATUS = DATA / "createhub" / "_status"

# 「文件」页的根目录在 services/file_roots.py（worker 的管线也要读同一张表）。
TEXT_EXTS = {".md", ".markdown", ".txt", ".json", ".yaml", ".yml", ".csv", ".log", ".html"}

STAGES = ("1-稿件", "2-出片中", "3-待确认", "4-待发布", "5-已发布")
# 一个上传文件的上限。素材包是文字和截图，偶尔一段录屏；再大的东西不该经网页传。
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
UPLOAD_EXTS = {".md", ".markdown", ".txt", ".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov"}

# 网页能请宿主机做的事。值是给人看的名字。
OPS_ACTIONS = {
    "library_refresh": "刷新素材库索引",
    "web_tutorials": "搜一次网络教程",
    "beatreel_status": "刷新出片引擎状态和模板",
    "tutorial_topics_refill": "给教程选题池补一批题",
    "beatreel_config": "改 beatreel 用的模型",
    "beatreel_models": "列 beatreel 可选的模型",
    "unit_set": "开关定时器",
    "article_publish": "发布图文",
    "account_check": "检查账号登录",
    "account_login": "扫码登录账号",
    "account_login_cancel": "取消扫码登录",
    "account_login_input": "操作登录画面",
    "factory_status": "改稿件状态",
    "factory_write": "保存稿件正文",
}
# 稿件台上人能点的状态变化：(所在阶段, 现在的状态) → 允许改成的状态。
# 和 pipeline/content-factory/watch.mjs 的状态机对得上：只有 done 和 approved 是人写的，
# 其余由状态机自己改；failed 改回 done 就是重试。
FACTORY_TRANSITIONS: dict[tuple[str, str], set[str]] = {
    ("1-稿件", "draft"): {"done"},
    ("1-稿件", "done"): {"draft"},
    ("2-出片中", "failed"): {"rendering"},
    ("3-待确认", "review"): {"approved", "done"},
    ("3-待确认", "approved"): {"review"},
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _safe_name(name: str) -> str:
    """一个路径片段（目录名、文件名）：不许分隔符、不许以点开头、不许控制字符。"""
    name = (name or "").strip()
    if not name or name.startswith(".") or "/" in name or "\\" in name or len(name) > 200:
        raise HTTPException(400, "名字不合法")
    if any(ord(c) < 32 for c in name):
        raise HTTPException(400, "名字不合法")
    return name


def _inside(root: Path, rel: str) -> Path:
    """root 下的相对路径 → 绝对路径，出了 root 就拒绝；点开头的段（.git 之类）也不给。"""
    if any(part.startswith(".") for part in Path(rel).parts):
        raise HTTPException(400, "路径不合法")
    p = (root / rel).resolve()
    if p != root.resolve() and root.resolve() not in p.parents:
        raise HTTPException(400, "路径不合法")
    return p


def _frontmatter(text: str) -> dict[str, str]:
    """index.md 顶部 --- 之间的「键: 值」。和 watch.mjs 的 readItem 同一个读法。"""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    out: dict[str, str] = {}
    for line in text[4:end].split("\n"):
        m = re.match(r"^([^\s:#][^:]*):\s*(.*)$", line)
        if m:
            out[m.group(1).strip()] = re.sub(r"\s+#.*$", "", m.group(2)).strip()
    return out


def _read_json(path: Path) -> dict | list | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ 宿主机助手
class OpsIn(BaseModel):
    action: str
    payload: dict = Field(default_factory=dict)


def _ops_out(r: OpsRequest) -> dict:
    return {
        "id": r.id,
        "action": r.action,
        "label": OPS_ACTIONS.get(r.action, r.action),
        "payload": json.loads(r.payload) if r.payload else {},
        "status": r.status,
        "result": r.result,
        "created_at": r.created_at,
        "started_at": r.started_at,
        "finished_at": r.finished_at,
    }


def _queue_ops(db: Session, action: str, payload: dict) -> OpsRequest:
    if action not in OPS_ACTIONS:
        raise HTTPException(400, f"没有这个动作：{action}")
    # 同一个动作、同一份参数已经在排队或在跑，就不再排一次（连点两下按钮是常事）。
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    same = db.execute(
        select(OpsRequest).where(
            OpsRequest.action == action,
            OpsRequest.payload == raw,
            OpsRequest.status.in_(["pending", "running"]),
        )
    ).scalars().first()
    if same is not None:
        return same
    r = OpsRequest(action=action, payload=raw, status="pending")
    db.add(r)
    db.flush()
    return r


@router.post("/ops", status_code=201)
def request_ops(body: OpsIn, db: Session = Depends(get_db)) -> dict:
    """网页上的「刷新素材库」「搜一次网络教程」「刷新引擎状态」。改稿件走下面专门的接口。"""
    if body.action not in ("library_refresh", "web_tutorials", "beatreel_status"):
        raise HTTPException(400, "这个动作不能直接点")
    r = _queue_ops(db, body.action, {})
    db.commit()
    return _ops_out(r)


@router.get("/ops")
def list_ops(db: Session = Depends(get_db), limit: int = Query(default=30, ge=1, le=200)) -> list[dict]:
    rows = db.execute(select(OpsRequest).order_by(OpsRequest.id.desc()).limit(limit)).scalars()
    return [_ops_out(r) for r in rows]


@router.get("/ops/next")
def claim_ops(db: Session = Depends(get_db)) -> dict:
    """宿主机助手来领活。跑了 30 分钟还没回话的当它死了，放回队列。"""
    stale = _now() - timedelta(minutes=30)
    for r in db.execute(
        select(OpsRequest).where(OpsRequest.status == "running", OpsRequest.started_at < stale)
    ).scalars():
        r.status = "pending"
        r.started_at = None
    r = db.execute(
        select(OpsRequest).where(OpsRequest.status == "pending").order_by(OpsRequest.id).limit(1)
    ).scalar_one_or_none()
    if r is None:
        db.commit()
        return {"job": None}
    r.status = "running"
    r.started_at = _now()
    db.commit()
    return {"job": _ops_out(r)}


class OpsResult(BaseModel):
    ok: bool
    result: str = ""


@router.post("/ops/{ops_id}/result")
def ops_result(ops_id: int, body: OpsResult, db: Session = Depends(get_db)) -> dict:
    r = db.get(OpsRequest, ops_id)
    if r is None:
        raise HTTPException(404, "没有这个请求")
    r.status = "done" if body.ok else "failed"
    r.result = body.result[:8000]
    r.finished_at = _now()
    db.commit()
    return _ops_out(r)


# ------------------------------------------------------------------ 素材库
@router.get("/library")
def library(db: Session = Depends(get_db)) -> dict:
    """教程库（蓝皮书、社区案例、网络教程）每一条，带队列状态；再加上网络教程的收录账本摘要。"""
    items = createhub.load_tutorial_library()
    tasks = {
        t.slug: t
        for t in db.execute(select(CreateTask).where(CreateTask.kind == CreateTaskKind.tutorial)).scalars()
    }
    out = []
    for item in items:
        task = tasks.get(createhub.slug_for_tutorial(str(item["key"])))
        out.append({**item, "task": {"id": task.id, "status": task.status.value} if task else None,
                    "has_preview": (STATUS / "tutorial-units" / f"{item['key']}.json").is_file()})
    ledger = _read_json(LIBRARY / "网络教程" / "_已收.json") or {}
    collected = ledger.get("collected") if isinstance(ledger, dict) else None
    web = []
    for url, rec in (collected or {}).items():
        if not isinstance(rec, dict):
            continue
        web.append({
            "url": url,
            "title": rec.get("title") or url,
            "at": rec.get("at"),
            "skipped": rec.get("skipped"),
            "dir": rec.get("dir"),
        })
    web.sort(key=lambda w: str(w.get("at") or ""), reverse=True)
    index = _read_json(STATUS / "tutorials.json")
    return {
        "updated_at": index.get("updated_at") if isinstance(index, dict) else None,
        "count": len(out),
        "remaining": sum(1 for i in out if i["task"] is None),
        "items": out,
        "web": {
            "collected": sum(1 for w in web if not w["skipped"]),
            "skipped": sum(1 for w in web if w["skipped"]),
            "recent": web[:60],
        },
    }


@router.get("/library/unit/{key}")
def library_unit(key: str) -> dict:
    """一条教程的正文和截图（宿主机刷新素材库时备好的预览）。图片地址是 library://相对路径。"""
    if not re.fullmatch(r"[a-f0-9]{6,16}", key):
        raise HTTPException(400, "key 不合法")
    data = _read_json(STATUS / "tutorial-units" / f"{key}.json")
    if not isinstance(data, dict):
        raise HTTPException(404, "这一条还没有预览：在素材库里点「刷新素材库」")
    return data


@router.get("/library/file")
def library_file(path: str = Query(min_length=1, max_length=1000)) -> FileResponse:
    p = _inside(LIBRARY, path)
    if not p.is_file():
        raise HTTPException(404, "没有这个文件")
    return FileResponse(p)


# ------------------------------------------------------------------ 上传
class UploadIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=4000)


def _pack_owner(d: Path) -> int | None:
    """素材包是谁的：meta.json 里的 owner_id（多用户，2026-10-09）。没有 = 管理员的（老素材包）。"""
    meta = _read_json(d / "meta.json") or {}
    owner = meta.get("owner_id") if isinstance(meta, dict) else None
    return owner if isinstance(owner, int) else None


def _can_see(request: Request, d: Path) -> bool:
    p = principal_of(request)
    return p.is_admin or _pack_owner(d) == p.user_id


def _pack_dir(upload_id: str, request: Request) -> Path:
    if not re.fullmatch(r"[a-z0-9-]{6,40}", upload_id or ""):
        raise HTTPException(400, "素材包 id 不合法")
    d = UPLOADS / upload_id
    # 别人的素材包对成员来说就是不存在。
    if not d.is_dir() or not _can_see(request, d):
        raise HTTPException(404, "没有这个素材包")
    return d


def _pack_out(d: Path, task: CreateTask | None) -> dict:
    meta = _read_json(d / "meta.json") or {}
    files = []
    fdir = d / "files"
    if fdir.is_dir():
        for f in sorted(fdir.iterdir()):
            if f.is_file():
                files.append({"name": f.name, "size": f.stat().st_size})
    return {
        "id": d.name,
        "title": meta.get("title") or d.name,
        "note": meta.get("note") or "",
        "created_at": meta.get("created_at"),
        "owner_id": meta.get("owner_id"),
        "files": files,
        "task": {"id": task.id, "status": task.status.value, "error": task.error} if task else None,
    }


@router.get("/uploads")
def list_uploads(request: Request, db: Session = Depends(get_db)) -> list[dict]:
    if not UPLOADS.is_dir():
        return []
    tasks = {
        t.slug: t
        for t in db.execute(select(CreateTask).where(CreateTask.kind == CreateTaskKind.upload)).scalars()
    }
    packs = [d for d in UPLOADS.iterdir() if d.is_dir() and not d.name.startswith(".") and _can_see(request, d)]
    packs.sort(key=lambda d: d.name, reverse=True)
    return [_pack_out(d, tasks.get(createhub.slug_for_upload(d.name))) for d in packs]


# 一个成员最多同时留几个素材包：上传目录在服务器盘上，不设上限一个人就能把盘塞满。
MEMBER_MAX_PACKS = 50


@router.post("/uploads", status_code=201)
def create_upload(body: UploadIn, request: Request) -> dict:
    """先建一个空素材包，再一个个往里传文件（PUT .../files/<文件名>）。"""
    p = principal_of(request)
    if not p.is_admin and UPLOADS.is_dir():
        mine = sum(1 for d in UPLOADS.iterdir() if d.is_dir() and _pack_owner(d) == p.user_id)
        if mine >= MEMBER_MAX_PACKS:
            raise HTTPException(409, f"素材包最多留 {MEMBER_MAX_PACKS} 个，先删掉一些旧的")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    upload_id = f"{stamp}-{secrets.token_hex(2)}"
    d = UPLOADS / upload_id
    (d / "files").mkdir(parents=True, exist_ok=False)
    meta = {"title": body.title.strip(), "note": body.note.strip(), "created_at": _now().isoformat()}
    if p.user_id is not None:
        meta["owner_id"] = p.user_id
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return _pack_out(d, None)


@router.patch("/uploads/{upload_id}")
def update_upload(upload_id: str, body: UploadIn, request: Request) -> dict:
    d = _pack_dir(upload_id, request)
    meta = _read_json(d / "meta.json") or {}
    meta.update({"title": body.title.strip(), "note": body.note.strip()})
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return _pack_out(d, None)


@router.put("/uploads/{upload_id}/files/{name}")
async def put_upload_file(upload_id: str, name: str, request: Request) -> dict:
    """请求体就是文件本身（不走 multipart：镜像里没有 python-multipart，为它重建整层依赖不值）。"""
    d = _pack_dir(upload_id, request)
    name = _safe_name(name)
    if Path(name).suffix.lower() not in UPLOAD_EXTS:
        raise HTTPException(400, f"只收这些类型：{'、'.join(sorted(UPLOAD_EXTS))}")
    target = d / "files" / name
    tmp = target.with_name(f".{name}.part")
    size = 0
    with tmp.open("wb") as fh:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                fh.close()
                tmp.unlink(missing_ok=True)
                raise HTTPException(413, "单个文件不能超过 200 MB")
            fh.write(chunk)
    if size == 0:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, "文件是空的")
    tmp.replace(target)
    return {"name": name, "size": size}


@router.get("/uploads/{upload_id}/files/{name}")
def get_upload_file(upload_id: str, name: str, request: Request) -> FileResponse:
    p = _pack_dir(upload_id, request) / "files" / _safe_name(name)
    if not p.is_file():
        raise HTTPException(404, "没有这个文件")
    return FileResponse(p)


@router.delete("/uploads/{upload_id}/files/{name}", status_code=204)
def delete_upload_file(upload_id: str, name: str, request: Request) -> Response:
    p = _pack_dir(upload_id, request) / "files" / _safe_name(name)
    p.unlink(missing_ok=True)
    return Response(status_code=204)


@router.delete("/uploads/{upload_id}", status_code=204)
def delete_upload(upload_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    d = _pack_dir(upload_id, request)
    task = db.execute(
        select(CreateTask).where(CreateTask.slug == createhub.slug_for_upload(upload_id))
    ).scalar_one_or_none()
    if task is not None and task.status in (CreateTaskStatus.pending, CreateTaskStatus.running):
        raise HTTPException(409, "这个素材包正在排队或出片，先在队列里移除")
    shutil.rmtree(d)
    return Response(status_code=204)


@router.post("/uploads/{upload_id}/video", status_code=201)
def upload_to_video(upload_id: str, request: Request, db: Session = Depends(get_db)) -> dict:
    d = _pack_dir(upload_id, request)
    if not any((d / "files").iterdir()):
        raise HTTPException(409, "素材包是空的，先传文字或图片")
    meta = _read_json(d / "meta.json") or {}
    existing = db.execute(
        select(CreateTask).where(CreateTask.slug == createhub.slug_for_upload(upload_id))
    ).scalar_one_or_none()
    # 新排一条、或者把失败的放回队列，都是再花一次钱：占成员当天的额度。
    if existing is None or existing.status == CreateTaskStatus.failed:
        check_video_quota(db, request)
    task, created = createhub.enqueue_upload(
        db, upload_id, str(meta.get("title") or upload_id), owner_id=_pack_owner(d)
    )
    db.commit()
    return {"task_id": task.id, "status": task.status.value, "created": created}


# ------------------------------------------------------------------ 稿件台（内容工厂）
def _item_dir(stage: str, slug: str) -> Path:
    if stage not in STAGES:
        raise HTTPException(400, "没有这个阶段")
    d = FACTORY / stage / _safe_name(slug)
    if not d.is_dir():
        raise HTTPException(404, "没有这条稿件（可能已经被状态机搬去下一个阶段了）")
    return d


def _item_out(stage: str, d: Path, *, full: bool = False) -> dict:
    idx = d / "index.md"
    try:
        text = idx.read_text(encoding="utf-8")
    except OSError:
        text = ""
    fm = _frontmatter(text)
    vdir = d / "video"
    videos = sorted(f.name for f in vdir.iterdir() if f.suffix == ".mp4") if vdir.is_dir() else []
    out = {
        "stage": stage,
        "slug": d.name,
        "title": fm.get("title") or d.name,
        "status": fm.get("status") or "",
        "kind": fm.get("类型") or "",
        "engine": fm.get("引擎") or "legacy",
        "source": fm.get("来源") or "",
        "url": fm.get("原文") or "",
        "created": fm.get("创建") or "",
        "video": next((v for v in videos if v.endswith("-bgm.mp4")), videos[0] if videos else None),
        "failed_log": (d / "出片失败.log").is_file(),
        "mtime": datetime.fromtimestamp(idx.stat().st_mtime if idx.exists() else d.stat().st_mtime, timezone.utc),
        "actions": sorted(FACTORY_TRANSITIONS.get((stage, fm.get("status") or ""), set())),
        "editable": stage in ("1-稿件", "3-待确认") and (fm.get("status") or "") in ("draft", "review", "done"),
    }
    if full:
        out["text"] = text
        out["files"] = sorted(
            str(p.relative_to(d)) for p in d.rglob("*") if p.is_file() and len(p.relative_to(d).parts) <= 2
        )[:300]
        if out["failed_log"]:
            try:
                out["failed_tail"] = (d / "出片失败.log").read_text(encoding="utf-8")[-3000:]
            except OSError:
                pass
    return out


@router.get("/factory")
def factory(db: Session = Depends(get_db), limit: int = Query(default=60, ge=1, le=500)) -> dict:
    """五个阶段各有哪些稿件。已发布只给最近的几条，其余阶段全给。"""
    pending = {
        (json.loads(r.payload or "{}").get("stage"), json.loads(r.payload or "{}").get("slug")): r.status
        for r in db.execute(
            select(OpsRequest).where(
                OpsRequest.action.in_(["factory_status", "factory_write"]),
                OpsRequest.status.in_(["pending", "running"]),
            )
        ).scalars()
    }
    stages = []
    for stage in STAGES:
        sdir = FACTORY / stage
        dirs = [d for d in sdir.iterdir() if d.is_dir() and not d.name.startswith(".")] if sdir.is_dir() else []
        items = [_item_out(stage, d) for d in dirs]
        items.sort(key=lambda i: i["mtime"], reverse=True)
        total = len(items)
        if stage == "5-已发布":
            items = items[:limit]
        for i in items:
            i["pending_op"] = pending.get((stage, i["slug"]))
        stages.append({"stage": stage, "total": total, "items": items})
    system = _read_json(STATUS / "system.json") or {}
    timer = None
    for m in (system.get("modules") or []) if isinstance(system, dict) else []:
        if m.get("id") == "content-factory":
            st = m.get("status") or {}
            timer = {"state": st.get("state"), "text": st.get("text")}
    return {"mounted": FACTORY.is_dir(), "stages": stages, "state_machine": timer}


@router.get("/factory/{stage}/{slug}")
def factory_item(stage: str, slug: str) -> dict:
    return _item_out(stage, _item_dir(stage, slug), full=True)


@router.get("/factory/{stage}/{slug}/video")
def factory_video(stage: str, slug: str) -> FileResponse:
    d = _item_dir(stage, slug)
    item = _item_out(stage, d)
    if not item["video"]:
        raise HTTPException(404, "这条还没有成片")
    return FileResponse(d / "video" / item["video"], media_type="video/mp4")


@router.get("/factory/{stage}/{slug}/file")
def factory_file(stage: str, slug: str, path: str = Query(min_length=1, max_length=400)) -> FileResponse:
    p = _inside(_item_dir(stage, slug), path)
    if not p.is_file():
        raise HTTPException(404, "没有这个文件")
    return FileResponse(p)


class StatusIn(BaseModel):
    status: str
    # 点「通过」时一起定：发哪几个平台、每个平台发哪个号（2026-10-05 多账号）。不给就和以前一样。
    platforms: list[str] | None = None
    accounts: dict[str, str] | None = None


@router.post("/factory/{stage}/{slug}/status", status_code=202)
def factory_set_status(stage: str, slug: str, body: StatusIn, db: Session = Depends(get_db)) -> dict:
    d = _item_dir(stage, slug)
    current = _item_out(stage, d)["status"]
    allowed = FACTORY_TRANSITIONS.get((stage, current), set())
    if body.status not in allowed:
        raise HTTPException(409, f"{stage} 里状态是 {current or '空'} 的稿件不能改成 {body.status}")
    if body.status == "approved":
        # 成员排的片子（多用户，2026-10-09）也会出现在稿件台上，但「通过」= 交给分发器发到管理员的号上
        # （watch.mjs 没写平台就发全部平台）。成员的成片只给他自己下载，这里挡死。目录名就是任务 slug。
        task = db.execute(select(CreateTask).where(CreateTask.slug == slug)).scalar_one_or_none()
        if task is not None and task.owner_id is not None:
            owner = db.get(User, task.owner_id)
            if owner is None or owner.role != "admin":
                raise HTTPException(409, "这是成员排的片子，只给他自己下载，不能通过发布到你的账号")
    fm: dict[str, str] = {}
    if body.status == "approved" and body.platforms is not None:
        plats = [p for p in body.platforms if p in ("douyin", "xiaohongshu", "kuaishou", "bilibili")]
        if not plats:
            raise HTTPException(400, "至少选一个平台")
        fm["上传平台"] = f"[{', '.join(plats)}]"
        pairs = [f"{p}={k}" for p, k in (body.accounts or {}).items()
                 if p in plats and re.fullmatch(r"[a-z0-9_-]{1,32}", k or "")]
        if pairs:
            fm["上传账号"] = ";".join(pairs)
    r = _queue_ops(db, "factory_status", {"stage": stage, "slug": slug, "from": current, "status": body.status, "fm": fm})
    db.commit()
    return _ops_out(r)


class TextIn(BaseModel):
    text: str = Field(min_length=10, max_length=200_000)


@router.put("/factory/{stage}/{slug}/text", status_code=202)
def factory_set_text(stage: str, slug: str, body: TextIn, db: Session = Depends(get_db)) -> dict:
    d = _item_dir(stage, slug)
    item = _item_out(stage, d)
    if not item["editable"]:
        raise HTTPException(409, "这个阶段、这个状态的稿件不能在网页上改")
    if not body.text.startswith("---"):
        raise HTTPException(400, "开头的 --- 属性块不能删（状态机靠它认稿件）")
    r = _queue_ops(db, "factory_write", {"stage": stage, "slug": slug, "text": body.text})
    db.commit()
    return _ops_out(r)


# ------------------------------------------------------------------ 出片引擎
@router.get("/engine")
def engine(db: Session = Depends(get_db)) -> dict:
    """现在用哪个引擎、beatreel 活着没有、有哪些模板（宿主机助手每 10 分钟写一份）。"""
    conf = runtime_settings.load(db, fresh=True)
    status = _read_json(STATUS / "beatreel.json")
    return {
        "engine": conf.get("createhub_engine") or "legacy",
        "template": conf.get("createhub_beatreel_template") or "auto",
        "aspect": conf.get("createhub_beatreel_aspect") or "",
        "beatreel": status if isinstance(status, dict) else None,
    }


# beatreel 的模型设置。beatreel 只听宿主机的 127.0.0.1，容器够不着它，所以改配置、列模型
# 都是记一条 ops_request 让工作台助手转交（ops/ops_runner.py 里有同一张白名单，交出去前再验一次）。
# 只放选模型用得到的键；密钥只能写成 env:变量名，指向 beatreel 自己 keys.env 里的变量——
# 密钥本身不经过 InfoHub，也不进数据库。
BEATREEL_EDITABLE: dict[str, tuple[str, ...]] = {
    "llm": ("provider", "baseUrl", "model", "apiKey"),
    "image": ("provider", "baseUrl", "model", "size", "apiKey"),
    "tts": ("provider", "baseUrl", "model", "voice", "rate", "apiKey"),
    "video": ("provider", "baseUrl", "model", "resolution", "apiKey"),
}
_ENV_REF = re.compile(r"env:[A-Za-z_][A-Za-z0-9_]*")


def _beatreel_sections(body: dict, only: tuple[str, ...] = tuple(BEATREEL_EDITABLE)) -> dict:
    out: dict = {}
    for section, sec in body.items():
        if section not in only or not isinstance(sec, dict):
            raise HTTPException(400, f"beatreel 配置里没有能在这里改的「{section}」")
        clean: dict = {}
        for key, value in sec.items():
            if key not in BEATREEL_EDITABLE[section]:
                raise HTTPException(400, f"{section}.{key} 不能在这里改")
            if key == "rate":
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    raise HTTPException(400, "语速要是数字") from None
                if not 0.5 <= value <= 2:
                    raise HTTPException(400, "语速在 0.5 到 2 之间")
            else:
                value = "" if value is None else str(value).strip()
                if len(value) > 300:
                    raise HTTPException(400, f"{section}.{key} 太长")
                if key == "apiKey" and value and not _ENV_REF.fullmatch(value):
                    raise HTTPException(400, "密钥只能选 env:变量名（指向 beatreel 的 keys.env），不收密钥本身")
                if key == "baseUrl" and value and not re.match(r"https?://", value):
                    raise HTTPException(400, "Base URL 要以 http:// 或 https:// 开头")
            clean[key] = value
        if clean:
            out[section] = clean
    if not out:
        raise HTTPException(400, "没有要改的项")
    return out


@router.post("/engine/beatreel/config", status_code=202)
def beatreel_config(body: dict, db: Session = Depends(get_db)) -> dict:
    """改 beatreel 用的模型：{"image": {"provider": "junli", "model": "..."}}，没提到的键不动。"""
    r = _queue_ops(db, "beatreel_config", _beatreel_sections(body))
    db.commit()
    return _ops_out(r)


class ModelsIn(BaseModel):
    section: str
    config: dict = Field(default_factory=dict)


@router.post("/engine/beatreel/models", status_code=202)
def beatreel_models(body: ModelsIn, db: Session = Depends(get_db)) -> dict:
    """按页面上（可能还没保存）的服务商、地址、密钥，问 beatreel 能选哪些模型。结果是 JSON 文本。"""
    if body.section not in ("llm", "image"):
        raise HTTPException(400, "只有 llm 和 image 能列模型")
    sections = _beatreel_sections({body.section: body.config}, (body.section,)) if body.config else {}
    r = _queue_ops(db, "beatreel_models", {"section": body.section, **sections})
    db.commit()
    return _ops_out(r)


# ------------------------------------------------------------------ 文件
# 一个像网盘的视图：产线用到的素材、稿件、教程散在好几个目录（有的还在同步树里），
# 原来网页上一个都看不到。这里一层一层地列，点开预览，挑一个文件或文件夹「做成视频」。


def _file_root(root: str) -> Path:
    item = FILE_ROOTS.get(root)
    if item is None:
        raise HTTPException(404, "没有这个根目录")
    base = item[1]
    if not base.is_dir():
        raise HTTPException(404, f"「{item[0]}」没有挂进来（服务器 .env 里没配这个目录）")
    return base


def _file_rel(base: Path, p: Path) -> str:
    rel = p.relative_to(base.resolve()).as_posix()
    return "" if rel == "." else rel


@router.get("/files/roots")
def file_roots() -> list[dict]:
    return [
        {"id": key, "label": label, "desc": desc, "mounted": path.is_dir()}
        for key, (label, path, desc) in FILE_ROOTS.items()
    ]


@router.get("/files")
def list_files(
    db: Session = Depends(get_db),
    root: str = Query(min_length=1, max_length=20),
    path: str = Query(default="", max_length=1000),
) -> dict:
    """列一层。目录在前，按名字排；文件夹只数直接子项，不往下递归（tuoken/成片 有几十 G）。"""
    base = _file_root(root)
    d = _inside(base, path) if path else base.resolve()
    if not d.is_dir():
        raise HTTPException(404, "没有这个文件夹")
    items = []
    for child in d.iterdir():
        if child.name.startswith(".") or child.name in FILE_SKIP:
            continue
        try:
            st = child.stat()
        except OSError:
            continue
        if child.is_dir():
            try:
                n = sum(1 for c in child.iterdir() if not c.name.startswith("."))
            except OSError:
                n = None
            items.append({"name": child.name, "type": "dir", "count": n,
                          "mtime": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()})
        else:
            items.append({"name": child.name, "type": "file", "size": st.st_size,
                          "mtime": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()})
    items.sort(key=lambda i: (i["type"] != "dir", i["name"].lower()))
    rel = _file_rel(base, d)
    # 这个文件夹 / 里面的文件做过视频没有：按 slug 查一次。
    slugs = {createhub.slug_for_file(root, rel)} | {
        createhub.slug_for_file(root, f"{rel}/{i['name']}" if rel else i["name"]) for i in items
    }
    tasks = {
        t.slug: t for t in db.execute(select(CreateTask).where(CreateTask.slug.in_(slugs))).scalars()
    }

    def task_of(p: str) -> dict | None:
        t = tasks.get(createhub.slug_for_file(root, p))
        return {"id": t.id, "status": t.status.value} if t else None

    for i in items:
        i["task"] = task_of(f"{rel}/{i['name']}" if rel else i["name"])
    return {
        "root": root,
        "label": FILE_ROOTS[root][0],
        "path": rel,
        "items": items[:2000],
        "truncated": len(items) > 2000,
        "task": task_of(rel) if rel else None,
    }


@router.get("/files/raw")
def file_raw(
    root: str = Query(min_length=1, max_length=20),
    path: str = Query(min_length=1, max_length=1000),
    download: bool = False,
) -> FileResponse:
    base = _file_root(root)
    p = _inside(base, path)
    if not p.is_file():
        raise HTTPException(404, "没有这个文件")
    media = "text/plain; charset=utf-8" if p.suffix.lower() in TEXT_EXTS - {".html", ".json"} else None
    return FileResponse(p, media_type=media, filename=p.name if download else None,
                        content_disposition_type="attachment" if download else "inline")


class FileVideoIn(BaseModel):
    root: str = Field(min_length=1, max_length=20)
    path: str = Field(min_length=1, max_length=1000)
    title: str = Field(default="", max_length=600)
    brief: str = Field(default="", max_length=4000)


@router.post("/files/video", status_code=201)
def file_to_video(body: FileVideoIn, db: Session = Depends(get_db)) -> dict:
    """把一个文件或文件夹排进视频队列（beatreel 引擎）。文件夹里的文字和图片一起交给它。"""
    base = _file_root(body.root)
    p = _inside(base, body.path)
    if not p.exists():
        raise HTTPException(404, "没有这个文件或文件夹")
    if p.is_file() and p.suffix.lower() not in {".md", ".markdown", ".txt", ".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        raise HTTPException(400, "只有文字（md / txt）和图片能做成视频；别的文件放进一个文件夹再选文件夹")
    rel = _file_rel(base, p)
    title = body.title.strip() or (p.stem if p.is_file() else p.name)
    task, created = createhub.enqueue_file(
        db, body.root, rel, title, body.brief.strip(), origin="manual", source=f"文件 · {FILE_ROOTS[body.root][0]}"
    )
    db.commit()
    return {"task": {"id": task.id, "status": task.status.value, "slug": task.slug}, "created": created}


# ------------------------------------------------------------------ 定时器开关
# 产线流程图上的「出片总开关」和各个定时器模块的开关。容器管不了宿主机的 systemd，
# 记一条请求让工作台助手去 enable --now / disable --now（开机也跟着这个状态）。
# 这里只验名字的样子；真正的白名单在 ops_runner：只认 modules.json 里登记过的 .timer。


class UnitIn(BaseModel):
    unit: str = Field(min_length=3, max_length=80)
    on: bool


@router.post("/units", status_code=202)
def set_unit(body: UnitIn, db: Session = Depends(get_db)) -> dict:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.timer", body.unit):
        raise HTTPException(400, "只能开关定时器")
    r = _queue_ops(db, "unit_set", {"unit": body.unit, "on": body.on})
    db.commit()
    return _ops_out(r)


# ------------------------------------------------------------------ 素材分组
# 「文件」页的分组（2026-10-03）：一组是一张收藏夹，组里是对文件 / 文件夹的引用，可以跨根目录；
# 往组里上传的东西落在 uploads/groups/<组 id>/，保留文件夹结构，再作为引用加进组。
# 键值标签只用来归类、筛选。选中几项加一句提示词就出一条视频；也可以让 AI 先规划成几条，人看过再排。

GROUP_UPLOAD_EXTS = UPLOAD_EXTS | {".gif", ".pdf"}
MAX_ITEMS_PER_VIDEO = 40


class TagsIn(BaseModel):
    name: str = Field(default="", max_length=80)
    tags: list[list[str]] | None = None
    note: str | None = Field(default=None, max_length=4000)


def _clean_tags(tags: list[list[str]] | None) -> list[list[str]]:
    out: list[list[str]] = []
    for pair in tags or []:
        if not isinstance(pair, list) or not pair:
            continue
        k = str(pair[0]).strip()[:40]
        v = str(pair[1]).strip()[:80] if len(pair) > 1 else ""
        if k:
            out.append([k, v])
    return out[:30]


def _group(db: Session, gid: int) -> AssetGroup:
    g = db.get(AssetGroup, gid)
    if g is None:
        raise HTTPException(404, "没有这个分组")
    return g


def _group_out(db: Session, g: AssetGroup) -> dict:
    count = len(db.execute(select(AssetGroupItem.id).where(AssetGroupItem.group_id == g.id)).all())
    try:
        tags = json.loads(g.tags or "[]")
    except ValueError:
        tags = []
    return {"id": g.id, "name": g.name, "tags": tags, "note": g.note or "", "count": count,
            "created_at": g.created_at.isoformat() if g.created_at else None}


@router.get("/groups")
def list_groups(db: Session = Depends(get_db)) -> list[dict]:
    return [_group_out(db, g) for g in db.execute(select(AssetGroup).order_by(AssetGroup.id)).scalars()]


@router.post("/groups", status_code=201)
def create_group(body: TagsIn, db: Session = Depends(get_db)) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "分组要有个名字")
    g = AssetGroup(name=name, tags=json.dumps(_clean_tags(body.tags), ensure_ascii=False), note=body.note or "")
    db.add(g)
    db.commit()
    return _group_out(db, g)


@router.patch("/groups/{gid}")
def update_group(gid: int, body: TagsIn, db: Session = Depends(get_db)) -> dict:
    g = _group(db, gid)
    if body.name.strip():
        g.name = body.name.strip()
    if body.tags is not None:
        g.tags = json.dumps(_clean_tags(body.tags), ensure_ascii=False)
    if body.note is not None:
        g.note = body.note
    db.commit()
    return _group_out(db, g)


@router.delete("/groups/{gid}", status_code=204)
def delete_group(gid: int, db: Session = Depends(get_db)) -> Response:
    """只删分组和组里的引用；文件本身（包括传进这个组的）都留着，在「我的素材包 / groups」下面。"""
    g = _group(db, gid)
    for it in db.execute(select(AssetGroupItem).where(AssetGroupItem.group_id == gid)).scalars():
        db.delete(it)
    db.delete(g)
    db.commit()
    return Response(status_code=204)


def _item_info(db: Session, root: str, path: str) -> dict:
    """一项引用现在的样子：在不在、是文件还是文件夹、多大、做过视频没有。"""
    item = FILE_ROOTS.get(root)
    out: dict = {"root": root, "root_label": item[0] if item else root, "path": path,
                 "name": path.rsplit("/", 1)[-1] or (item[0] if item else root), "type": "missing"}
    if item is None or not item[1].is_dir():
        return out
    try:
        p = _inside(item[1], path) if path else item[1].resolve()
    except HTTPException:
        return out
    if p.is_dir():
        out["type"] = "dir"
        try:
            out["count"] = sum(1 for c in p.iterdir() if not c.name.startswith("."))
        except OSError:
            out["count"] = None
    elif p.is_file():
        out["type"] = "file"
        out["size"] = p.stat().st_size
    t = db.execute(
        select(CreateTask).where(CreateTask.slug == createhub.slug_for_file(root, path))
    ).scalar_one_or_none()
    out["task"] = {"id": t.id, "status": t.status.value} if t else None
    return out


@router.get("/groups/{gid}/items")
def group_items(gid: int, db: Session = Depends(get_db)) -> dict:
    g = _group(db, gid)
    rows = db.execute(
        select(AssetGroupItem).where(AssetGroupItem.group_id == gid).order_by(AssetGroupItem.id)
    ).scalars()
    return {"group": _group_out(db, g), "items": [{"id": r.id, **_item_info(db, r.root, r.path)} for r in rows]}


class ItemRef(BaseModel):
    root: str = Field(min_length=1, max_length=20)
    path: str = Field(default="", max_length=1000)


class ItemsIn(BaseModel):
    items: list[ItemRef] = Field(min_length=1, max_length=500)


def _check_ref(ref: ItemRef) -> tuple[str, str]:
    base = _file_root(ref.root)
    p = _inside(base, ref.path) if ref.path else base.resolve()
    if not p.exists():
        raise HTTPException(404, f"没有这个文件或文件夹：{ref.path or ref.root}")
    return ref.root, _file_rel(base, p)


def _add_items(db: Session, gid: int, refs: list[tuple[str, str]]) -> int:
    have = {(r.root, r.path) for r in db.execute(select(AssetGroupItem).where(AssetGroupItem.group_id == gid)).scalars()}
    added = 0
    for root, path in refs:
        if (root, path) in have:
            continue
        db.add(AssetGroupItem(group_id=gid, root=root, path=path))
        have.add((root, path))
        added += 1
    return added


@router.post("/groups/{gid}/items", status_code=201)
def add_group_items(gid: int, body: ItemsIn, db: Session = Depends(get_db)) -> dict:
    _group(db, gid)
    added = _add_items(db, gid, [_check_ref(r) for r in body.items])
    db.commit()
    return {"added": added}


@router.delete("/groups/{gid}/items/{item_id}", status_code=204)
def remove_group_item(gid: int, item_id: int, db: Session = Depends(get_db)) -> Response:
    it = db.get(AssetGroupItem, item_id)
    if it is None or it.group_id != gid:
        raise HTTPException(404, "组里没有这一项")
    db.delete(it)
    db.commit()
    return Response(status_code=204)


@router.put("/groups/{gid}/upload")
async def upload_to_group(
    gid: int, request: Request, path: str = Query(min_length=1, max_length=1000), db: Session = Depends(get_db)
) -> dict:
    """往分组里传一个文件。path 是相对路径——传整个文件夹时带着文件夹结构（a/b/c.png）。

    落在 uploads/groups/<组 id>/<path>，最上一层（单个文件，或文件夹名）作为一项加进组。
    请求体就是文件本身，和素材包上传一样不走 multipart。
    """
    _group(db, gid)
    parts = [_safe_name(seg) for seg in path.replace("\\", "/").split("/") if seg]
    if not parts or len(parts) > 8:
        raise HTTPException(400, "路径不合法")
    if Path(parts[-1]).suffix.lower() not in GROUP_UPLOAD_EXTS:
        raise HTTPException(400, f"只收这些类型：{'、'.join(sorted(GROUP_UPLOAD_EXTS))}")
    base = UPLOADS / "groups" / str(gid)
    target = base.joinpath(*parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.part")
    size = 0
    with tmp.open("wb") as fh:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                fh.close()
                tmp.unlink(missing_ok=True)
                raise HTTPException(413, "单个文件不能超过 200 MB")
            fh.write(chunk)
    if size == 0:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, "文件是空的")
    tmp.replace(target)
    _add_items(db, gid, [("uploads", f"groups/{gid}/{parts[0]}")])
    db.commit()
    return {"path": "/".join(parts), "size": size}


class AssetVideoIn(BaseModel):
    items: list[ItemRef] = Field(min_length=1, max_length=MAX_ITEMS_PER_VIDEO)
    title: str = Field(default="", max_length=600)
    prompt: str = Field(default="", max_length=4000)


@router.post("/assets/video", status_code=201)
def assets_to_video(body: AssetVideoIn, db: Session = Depends(get_db)) -> dict:
    """选中的几项 + 一句提示词 → 一条视频（beatreel 引擎）。"""
    refs = [_check_ref(r) for r in body.items]
    title = body.title.strip() or (refs[0][1].rsplit("/", 1)[-1] if len(refs) == 1 else f"{len(refs)} 项素材")
    task, created = createhub.enqueue_files(
        db, [{"root": r, "path": p} for r, p in refs], title, body.prompt.strip(), origin="manual", source="文件 · 选中的素材"
    )
    db.commit()
    return {"task": {"id": task.id, "status": task.status.value, "slug": task.slug, "title": task.title}, "created": created}


# ---- AI 规划多条 ----
PLAN_SYSTEM = """你是短视频编导，手上是一批素材（文字稿、截图、资料）。用户会说想做什么样的视频。
你的任务：把素材规划成若干条短视频，每条讲清一件事。

规则：
- 只用给出的素材单元，用编号引用（units 里的 i）。一条视频可以用一个或几个单元；同一个单元一般只用一次。
- 素材撑不起的不做；宁可少几条，也不要硬凑。条数不超过用户说的上限。
- 每条给：title（片子标题，口语、具体，不超过 30 字）、units（编号列表）、brief（给出片引擎的要求：面向谁、讲哪几点、开头怎么抓人，60–200 字）。
- note：一句话说你为什么这样分（给用户看的）。

只输出 JSON：{"videos":[{"title":"...","units":[0,2],"brief":"..."}],"note":"..."}"""


def _units(refs: list[tuple[str, str]]) -> list[dict]:
    """把选中的几项展开成规划用的「素材单元」：文件是一个单元；文件夹里有文字或子文件夹的，
    按它的直接子项展开（一个子文件夹 / 一篇文字一个单元），只有图片的文件夹整个算一个。"""
    units: list[dict] = []
    for root, path in refs:
        base = FILE_ROOTS[root][1]
        p = _inside(base, path) if path else base.resolve()
        if p.is_file():
            units.append({"root": root, "path": path, "p": p})
            continue
        kids = sorted(
            (c for c in p.iterdir() if not c.name.startswith(".") and c.name not in FILE_SKIP
             and (c.is_dir() or c.suffix.lower() in {".md", ".markdown", ".txt"})),
            key=lambda c: c.name.lower(),
        )
        if kids:
            for c in kids:
                units.append({"root": root, "path": f"{path}/{c.name}" if path else c.name, "p": c})
        else:
            units.append({"root": root, "path": path, "p": p})
    return units[:120]


def _walk_limited(top: Path, limit: int, depth: int = 3) -> list[Path]:
    """按名字顺序往下走，最多 depth 层、limit 个文件就停。不用 rglob：它要先把整棵树走完，
    选中 tuoken 的内容目录时会一头扎进几十 G 的「成片」。"""
    out: list[Path] = []

    def go(d: Path, level: int) -> None:
        try:
            kids = sorted(d.iterdir(), key=lambda c: c.name.lower())
        except OSError:
            return
        for c in kids:
            if len(out) >= limit:
                return
            if c.name.startswith(".") or c.name in FILE_SKIP or c.name == "成片":
                continue
            if c.is_dir():
                if level < depth:
                    go(c, level + 1)
            else:
                out.append(c)

    go(top, 1)
    return out


def _peek(p: Path, budget: int) -> str:
    """给规划看的摘录：文字取开头，文件夹列出里面的文字（各取一点）和图片张数。"""
    if p.is_file():
        if p.suffix.lower() in {".md", ".markdown", ".txt"}:
            try:
                return p.read_text(encoding="utf-8", errors="replace")[:budget].strip()
            except OSError:
                return ""
        return f"（图片 {p.name}）"
    parts, images = [], 0
    for f in _walk_limited(p, 300):
        if f.is_file() and f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            images += 1
        elif f.is_file() and f.suffix.lower() in {".md", ".markdown", ".txt"} and sum(map(len, parts)) < budget:
            try:
                text = f.read_text(encoding="utf-8", errors="replace")[:400].strip()
            except OSError:
                continue
            parts.append(f"[{f.relative_to(p).as_posix()}] {text}")
    return "\n".join(parts)[:budget] + (f"\n（另有 {images} 张图）" if images else "")


class PlanIn(BaseModel):
    items: list[ItemRef] = Field(min_length=1, max_length=200)
    instruction: str = Field(min_length=1, max_length=2000)
    max_videos: int = Field(default=5, ge=1, le=12)


@router.post("/assets/plan")
def plan_videos(body: PlanIn, db: Session = Depends(get_db)) -> dict:
    """AI 读选中的素材，规划成几条视频。**不排队**：返回方案，人改完再调 /assets/plan/commit。"""
    refs = [_check_ref(r) for r in body.items]
    units = _units(refs)
    budget = max(300, 14000 // max(1, len(units)))
    listing = "\n\n".join(
        f"### 单元 {i}：{u['path'] or u['root']}\n{_peek(u['p'], budget)}" for i, u in enumerate(units)
    )
    conf = runtime_settings.load(db)
    _b, api_key, _m = llm.resolve(conf, model_key="pain_model")
    if not api_key:
        raise HTTPException(409, "没配 AI 密钥（设置 → 内容处理 → AI 通路）")
    user = f"用户想要：{body.instruction.strip()}\n最多做 {body.max_videos} 条。\n\n素材单元：\n{listing}"
    try:
        # 用痛点打分那个模型：确认能通、便宜；默认模型 ai_model 在 nai 网关上没有渠道（见 pipelines.py）。
        raw = llm.chat(
            [{"role": "system", "content": PLAN_SYSTEM}, {"role": "user", "content": user}],
            conf, model_key="pain_model", temperature=0.3, timeout=150.0,
        )
        data = llm.parse_json(raw)
    except llm.LLMUnavailable as exc:
        raise HTTPException(502, f"AI 没规划出来：{exc}") from exc
    if not isinstance(data, dict):
        raise HTTPException(502, "AI 返回的不是一个对象，再点一次试试")
    videos = []
    for v in (data.get("videos") or [])[: body.max_videos]:
        if not isinstance(v, dict):
            continue
        idx = [i for i in (v.get("units") or []) if isinstance(i, int) and 0 <= i < len(units)]
        if not idx:
            continue
        videos.append({
            "title": str(v.get("title") or "").strip()[:120] or units[idx[0]]["path"].rsplit("/", 1)[-1],
            "brief": str(v.get("brief") or "").strip()[:2000],
            "items": [{"root": units[i]["root"], "path": units[i]["path"],
                       "name": units[i]["path"].rsplit("/", 1)[-1] or units[i]["root"]} for i in dict.fromkeys(idx)],
        })
    if not videos:
        raise HTTPException(502, "AI 没给出能用的方案（引用的素材编号不对），换个说法再试")
    return {"videos": videos, "note": str(data.get("note") or "")[:500], "units": len(units)}


class PlanVideo(BaseModel):
    title: str = Field(min_length=1, max_length=600)
    brief: str = Field(default="", max_length=4000)
    items: list[ItemRef] = Field(min_length=1, max_length=MAX_ITEMS_PER_VIDEO)


class PlanCommitIn(BaseModel):
    videos: list[PlanVideo] = Field(min_length=1, max_length=12)


@router.post("/assets/plan/commit", status_code=201)
def commit_plan(body: PlanCommitIn, db: Session = Depends(get_db)) -> dict:
    """人确认过的方案：每条排一个视频任务。"""
    out = []
    for v in body.videos:
        refs = [_check_ref(r) for r in v.items]
        task, created = createhub.enqueue_files(
            db, [{"root": r, "path": p} for r, p in refs], v.title.strip(), v.brief.strip(),
            origin="manual", source="文件 · AI 规划",
        )
        out.append({"id": task.id, "title": task.title, "created": created, "status": task.status.value})
    db.commit()
    return {"tasks": out}


# ------------------------------------------------------------------ 「文件」页直接上传
# 只有「我的素材包」（uploads）可写；别的根目录是只读挂载，网页上传的东西一律落在这里。
# 在根目录本身上传时放进「我的文件/」，免得和素材包（u-xxxx 目录）、分组上传（groups/）混在一起。
FREE_UPLOAD_DIR = "我的文件"


def _uploads_target(path: str) -> list[str]:
    parts = [_safe_name(seg) for seg in path.replace("\\", "/").split("/") if seg]
    if not parts or len(parts) > 10:
        raise HTTPException(400, "路径不合法")
    return parts


@router.put("/files/upload")
async def upload_file(
    request: Request,
    path: str = Query(min_length=1, max_length=1000),
) -> dict:
    """往「我的素材包」里传一个文件。path 是相对 uploads 的完整路径（带文件夹结构）。请求体就是文件本身。"""
    parts = _uploads_target(path)
    if Path(parts[-1]).suffix.lower() not in GROUP_UPLOAD_EXTS:
        raise HTTPException(400, f"只收这些类型：{'、'.join(sorted(GROUP_UPLOAD_EXTS))}")
    target = UPLOADS.joinpath(*parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.part")
    size = 0
    with tmp.open("wb") as fh:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                fh.close()
                tmp.unlink(missing_ok=True)
                raise HTTPException(413, "单个文件不能超过 200 MB")
            fh.write(chunk)
    if size == 0:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, "文件是空的")
    tmp.replace(target)
    return {"path": "/".join(parts), "size": size}


class MkdirIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


@router.post("/files/mkdir", status_code=201)
def make_dir(body: MkdirIn) -> dict:
    parts = _uploads_target(body.path)
    d = UPLOADS.joinpath(*parts)
    if d.exists():
        raise HTTPException(409, "已经有同名的了")
    d.mkdir(parents=True)
    return {"path": "/".join(parts)}


@router.delete("/files", status_code=204)
def delete_path(path: str = Query(min_length=1, max_length=1000)) -> Response:
    """删「我的素材包」里的一个文件或文件夹（文件夹连里面一起）。别的根目录只读，删不了。"""
    parts = _uploads_target(path)
    if parts == ["groups"]:
        raise HTTPException(400, "groups 是各个分组上传的文件，不能整个删")
    p = _inside(UPLOADS, "/".join(parts))
    if not p.exists():
        raise HTTPException(404, "没有这个文件或文件夹")
    if p.is_dir():
        shutil.rmtree(p)
    else:
        p.unlink()
    return Response(status_code=204)
