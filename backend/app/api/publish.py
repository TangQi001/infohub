"""发布记录（M7，2026-10-10）：每一次往平台发的尝试（publish_log），加上现在排着队的。

成员也能看（services/auth.MEMBER_ROUTES），只看自己的内容发出去的那些。
发布本身在 browser 容器里跑（app/modules/publish/queue.py），这里只读。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import CreateTask, PublishLog, SocialAccount
from ..services import runtime_settings
from ..services.accounts import ALL_PLATFORMS
from .auth import principal_of

router = APIRouter(prefix="/publish")


@router.get("/log")
def publish_log(request: Request, limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)) -> dict:
    p = principal_of(request)
    stmt = select(PublishLog, CreateTask, SocialAccount).join(CreateTask, CreateTask.id == PublishLog.task_id, isouter=True) \
        .join(SocialAccount, SocialAccount.id == PublishLog.account_id, isouter=True)
    if not p.is_admin:
        stmt = stmt.where(CreateTask.owner_id == p.user_id)
    rows = db.execute(stmt.order_by(PublishLog.id.desc()).limit(limit)).all()
    queued = select(CreateTask).where(CreateTask.publish_status.in_(["queued", "publishing"]))
    if not p.is_admin:
        queued = queued.where(CreateTask.owner_id == p.user_id)
    conf = runtime_settings.load(db)
    return {
        "enabled": bool(conf.get("publish_enabled")),
        "private": bool(conf.get("publish_private", True)),
        "window": str(conf.get("publish_window") or ""),
        "queue": [
            {"id": t.id, "title": t.title, "status": t.publish_status, "reviewed_at": t.reviewed_at}
            for t in db.execute(queued.order_by(CreateTask.reviewed_at)).scalars()
        ],
        "log": [
            {
                "id": log.id,
                "task_id": log.task_id,
                "title": task.title if task else f"#{log.task_id}",
                "platform": log.platform,
                "platform_label": ALL_PLATFORMS.get(log.platform, log.platform),
                "account": acc.name if acc else f"#{log.account_id}",
                "ok": log.ok,
                "url": log.url,
                "detail": log.detail,
                "seconds": log.seconds,
                "at": log.at,
            }
            for log, task, acc in rows
        ],
    }
