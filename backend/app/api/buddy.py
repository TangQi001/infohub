"""Buddy integration: admin accounts, completed MP4 import, idempotent dispatch.
No generation or automatic public posting: video uses the existing queue controls.
"""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
import os
import tempfile
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from ..config import settings
from ..db import get_db
from ..models import BuddyReceipt, CreateTask, CreateTaskKind, CreateTaskStatus
from ..services import accounts, articles, desk, runtime_settings, assets
from .auth import require_admin

router = APIRouter(prefix="/integrations/buddy", dependencies=[Depends(require_admin)])
PLATFORMS = {"douyin": "抖音", "xiaohongshu": "小红书", "csdn": "CSDN", "zhihu": "知乎"}
MAX_VIDEO = 200 * 1024 * 1024

def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def locked_receipt(db: Session, key: str, payload: dict) -> tuple[BuddyReceipt, dict | None]:
    """A PG transaction lock serializes concurrent retries before creating an ops row."""
    h = digest(payload)
    if db.bind.dialect.name == "postgresql":
        lock = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
    row = db.get(BuddyReceipt, key)
    if row:
        if row.payload_hash != h:
            raise HTTPException(409, "同一个任务编号不能提交不同内容")
        return row, json.loads(row.response_json)
    row = BuddyReceipt(request_key=key, payload_hash=h)
    db.add(row)
    db.flush()
    return row, None

def finish(db: Session, receipt: BuddyReceipt, response: dict) -> dict:
    # desk.out includes datetimes. Store JSON wire format, including for the first response.
    receipt.response_json = json.dumps(response, ensure_ascii=False, default=lambda v: v.isoformat())
    db.commit()
    return json.loads(receipt.response_json)

def valid_accounts(db: Session, targets: list[dict], media: str) -> list[dict]:
    permitted = {"article": {"csdn", "zhihu"}, "video": {"douyin", "xiaohongshu"}}[media]
    mine = accounts.owner_accounts(db, None)
    out = []
    for t in targets:
        plat, key = t.get("platform"), t.get("account")
        if plat not in permitted or any(x["platform"] == plat for x in out):
            raise HTTPException(400, "平台不支持这种内容或重复选择平台")
        a = next((a for a in mine if a.platform == plat and a.key == key and a.key != accounts.SEARCH_KEY), None)
        if a is None:
            raise HTTPException(400, "请选择管理员自己的发布账号")
        if not a.logged_in or not a.session_enc:
            raise HTTPException(409, f"{PLATFORMS[plat]}账号尚未登录，请先在 InfoHub 扫码")
        out.append({"platform": plat, "account": key})
    if not out:
        raise HTTPException(400, "至少选择一个发布目标")
    return out

@router.get("/catalog")
def catalog(db: Session = Depends(get_db)) -> dict:
    from sqlalchemy import select
    conf = runtime_settings.load(db)
    videos = db.execute(select(CreateTask).where(CreateTask.status == CreateTaskStatus.ready).order_by(CreateTask.id.desc()).limit(300)).scalars()
    admins = {a.owner_id for a in accounts.owner_accounts(db, None)}
    # Account-less admins may still own ready videos; use actual admin IDs as well.
    from ..models import User
    admins.update(u.id for u in db.execute(select(User).where(User.role == "admin")).scalars())
    return {"version": 1, "platforms": [{"id": k, "label": v, "media": "video" if k in ("douyin","xiaohongshu") else "article"} for k,v in PLATFORMS.items()],
            "accounts": [accounts.account_out(a) for a in accounts.owner_accounts(db, None) if a.platform in PLATFORMS and a.key != accounts.SEARCH_KEY],
            "videos": [desk.out(t, member=True) for t in videos if t.video_path and (t.owner_id is None or t.owner_id in admins)],
            "publish": {"enabled": bool(conf.get("publish_enabled")), "private": bool(conf.get("publish_private", True)), "window": conf.get("publish_window")},
            "max_video_bytes": MAX_VIDEO}

class ArticleIn(BaseModel):
    request_key: str = Field(pattern=r"^buddy-[a-f0-9]{64}$")
    workflow: str = Field(pattern=r"^wb-wf-tr-[a-z0-9-]{1,120}$")
    title: str = Field(min_length=1, max_length=200)
    markdown: str = Field(min_length=1, max_length=400000)
    targets: list[dict] = Field(min_length=1, max_length=2)
    mode: str = Field(default="draft", pattern=r"^(draft|publish)$")
    ai_generated: bool = True

@router.post("/articles", status_code=202)
def create_article(body: ArticleIn, db: Session = Depends(get_db)) -> dict:
    payload = body.model_dump(exclude={"request_key"})
    receipt, existing = locked_receipt(db, body.request_key, payload)
    if existing is not None:
        return existing
    targets = valid_accounts(db, body.targets, "article")
    try:
        art = articles.create(db, title=body.title, markdown=body.markdown, targets=targets, mode=body.mode,
                              origin="buddy", slug=body.workflow, ai_generated=body.ai_generated)
    except articles.ArticleError as exc:
        raise HTTPException(400, str(exc)) from exc
    return finish(db, receipt, articles.out(art))

class VideoIn(BaseModel):
    request_key: str = Field(pattern=r"^buddy-[a-f0-9]{64}$")
    workflow: str = Field(pattern=r"^wb-wf-tr-[a-z0-9-]{1,120}$")
    task_id: int = Field(gt=0)
    targets: dict[str, str] = Field(min_length=1, max_length=2)
    mode: str = Field(default="publish", pattern=r"^publish$")

def admin_task(db: Session, task_id: int) -> CreateTask:
    from ..models import User
    t = db.get(CreateTask, task_id)
    owner = db.get(User, t.owner_id) if t and t.owner_id else None
    if not t or (t.owner_id is not None and (owner is None or owner.role != "admin")):
        raise HTTPException(404, "没有这条管理员成片")
    return t

@router.post("/videos/queue", status_code=202)
def queue_video(body: VideoIn, db: Session = Depends(get_db)) -> dict:
    receipt, existing = locked_receipt(db, body.request_key, body.model_dump(exclude={"request_key"}))
    if existing is not None:
        return existing
    t = admin_task(db, body.task_id)
    targets = valid_accounts(db, [{"platform": p, "account": k} for p,k in body.targets.items()], "video")
    if t.status != CreateTaskStatus.ready or not t.video_path:
        raise HTTPException(409, "请先完成并导入成片")
    if t.publish_status in ("queued", "publishing", "done", "partial"):
        raise HTTPException(409, "成片已经提交过发布，请查看原任务结果")
    path = assets.video_path(Path(settings.data_dir) / "createhub", t.slug, t.owner_id)
    if not path.is_file():
        raise HTTPException(409, "成片文件不存在，不能提交发布")
    try:
        desk.approve(db, t, by=None, targets={t["platform"]: t["account"] for t in targets}, publish=True)
    except desk.DeskError as exc:
        raise HTTPException(409, str(exc)) from exc
    return finish(db, receipt, desk.out(t, member=True))

@router.post("/videos/import", status_code=201)
async def import_video(request: Request, workflow: str, title: str, db: Session = Depends(get_db)) -> dict:
    import re
    if not re.fullmatch(r"wb-wf-tr-[a-z0-9-]{1,120}", workflow) or not title.strip() or len(title) > 200:
        raise HTTPException(400, "工作流编号或标题不合法")
    if request.headers.get("content-type", "").split(";")[0] != "video/mp4":
        raise HTTPException(415, "仅支持 MP4 成片")
    base = Path(settings.data_dir) / "buddy-videos"
    base.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".upload-", dir=base)
    temp = Path(name); size = 0; hasher = hashlib.sha256(); header = bytearray()
    try:
        with os.fdopen(fd, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_VIDEO:
                    raise HTTPException(413, "成片不能超过 200MB")
                if len(header) < 16:
                    header.extend(chunk[:16-len(header)])
                hasher.update(chunk); f.write(chunk)
        if size < 12 or bytes(header[4:8]) != b"ftyp":
            raise HTTPException(400, "文件不是 MP4 成片")
        key = "buddy-" + digest({"workflow": workflow, "sha256": hasher.hexdigest()})
        receipt, existing = locked_receipt(db, key, {"workflow": workflow, "sha256": hasher.hexdigest()})
        if existing is not None:
            return existing
        slug = "buddy-v-" + key[6:46]; dest = base / slug; dest.mkdir(exist_ok=True)
        final = dest / (slug + ".mp4"); os.replace(temp, final)
        t = CreateTask(kind=CreateTaskKind.upload, status=CreateTaskStatus.ready, slug=slug,
                       title=title.strip(), source="Buddy 每日工作流", origin="buddy", video_path=str(final),
                       review_status="review", finished_at=datetime.now(timezone.utc), meta=json.dumps({"title":title.strip(),"workflow":workflow},ensure_ascii=False))
        db.add(t); db.flush()
        return finish(db, receipt, desk.out(t, member=True))
    finally:
        temp.unlink(missing_ok=True)

@router.get("/videos/{task_id}")
def stream_video(task_id: int, db: Session = Depends(get_db)) -> FileResponse:
    t = admin_task(db, task_id)
    if t.status != CreateTaskStatus.ready or not t.video_path:
        raise HTTPException(409, "没有成片")
    path = assets.video_path(Path(settings.data_dir) / "createhub", t.slug, t.owner_id)
    if not path.is_file():
        raise HTTPException(404, "成片文件不存在")
    return FileResponse(path, media_type="video/mp4")
