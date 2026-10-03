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
from ..models import CreateTask, CreateTaskKind, CreateTaskStatus, OpsRequest
from ..services import createhub, runtime_settings
from ..services.file_roots import FILE_ROOTS, FILE_SKIP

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
    "beatreel_config": "改 beatreel 用的模型",
    "beatreel_models": "列 beatreel 可选的模型",
    "unit_set": "开关定时器",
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


def _pack_dir(upload_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9-]{6,40}", upload_id or ""):
        raise HTTPException(400, "素材包 id 不合法")
    d = UPLOADS / upload_id
    if not d.is_dir():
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
        "files": files,
        "task": {"id": task.id, "status": task.status.value, "error": task.error} if task else None,
    }


@router.get("/uploads")
def list_uploads(db: Session = Depends(get_db)) -> list[dict]:
    if not UPLOADS.is_dir():
        return []
    tasks = {
        t.slug: t
        for t in db.execute(select(CreateTask).where(CreateTask.kind == CreateTaskKind.upload)).scalars()
    }
    packs = [d for d in UPLOADS.iterdir() if d.is_dir() and not d.name.startswith(".")]
    packs.sort(key=lambda d: d.name, reverse=True)
    return [_pack_out(d, tasks.get(createhub.slug_for_upload(d.name))) for d in packs]


@router.post("/uploads", status_code=201)
def create_upload(body: UploadIn) -> dict:
    """先建一个空素材包，再一个个往里传文件（PUT .../files/<文件名>）。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    upload_id = f"{stamp}-{secrets.token_hex(2)}"
    d = UPLOADS / upload_id
    (d / "files").mkdir(parents=True, exist_ok=False)
    meta = {"title": body.title.strip(), "note": body.note.strip(), "created_at": _now().isoformat()}
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return _pack_out(d, None)


@router.patch("/uploads/{upload_id}")
def update_upload(upload_id: str, body: UploadIn) -> dict:
    d = _pack_dir(upload_id)
    meta = _read_json(d / "meta.json") or {}
    meta.update({"title": body.title.strip(), "note": body.note.strip()})
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return _pack_out(d, None)


@router.put("/uploads/{upload_id}/files/{name}")
async def put_upload_file(upload_id: str, name: str, request: Request) -> dict:
    """请求体就是文件本身（不走 multipart：镜像里没有 python-multipart，为它重建整层依赖不值）。"""
    d = _pack_dir(upload_id)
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
def get_upload_file(upload_id: str, name: str) -> FileResponse:
    p = _pack_dir(upload_id) / "files" / _safe_name(name)
    if not p.is_file():
        raise HTTPException(404, "没有这个文件")
    return FileResponse(p)


@router.delete("/uploads/{upload_id}/files/{name}", status_code=204)
def delete_upload_file(upload_id: str, name: str) -> Response:
    p = _pack_dir(upload_id) / "files" / _safe_name(name)
    p.unlink(missing_ok=True)
    return Response(status_code=204)


@router.delete("/uploads/{upload_id}", status_code=204)
def delete_upload(upload_id: str, db: Session = Depends(get_db)) -> Response:
    d = _pack_dir(upload_id)
    task = db.execute(
        select(CreateTask).where(CreateTask.slug == createhub.slug_for_upload(upload_id))
    ).scalar_one_or_none()
    if task is not None and task.status in (CreateTaskStatus.pending, CreateTaskStatus.running):
        raise HTTPException(409, "这个素材包正在排队或出片，先在队列里移除")
    shutil.rmtree(d)
    return Response(status_code=204)


@router.post("/uploads/{upload_id}/video", status_code=201)
def upload_to_video(upload_id: str, db: Session = Depends(get_db)) -> dict:
    d = _pack_dir(upload_id)
    if not any((d / "files").iterdir()):
        raise HTTPException(409, "素材包是空的，先传文字或图片")
    meta = _read_json(d / "meta.json") or {}
    task, created = createhub.enqueue_upload(db, upload_id, str(meta.get("title") or upload_id))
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


@router.post("/factory/{stage}/{slug}/status", status_code=202)
def factory_set_status(stage: str, slug: str, body: StatusIn, db: Session = Depends(get_db)) -> dict:
    d = _item_dir(stage, slug)
    current = _item_out(stage, d)["status"]
    allowed = FACTORY_TRANSITIONS.get((stage, current), set())
    if body.status not in allowed:
        raise HTTPException(409, f"{stage} 里状态是 {current or '空'} 的稿件不能改成 {body.status}")
    r = _queue_ops(db, "factory_status", {"stage": stage, "slug": slug, "from": current, "status": body.status})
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
