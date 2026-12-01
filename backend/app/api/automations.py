"""Local timer inventory, user switches and a dedicated host-runner queue."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import OpsRequest
from ..services import ops, runtime_settings
from ..services.auth import RUNNER
from .auth import principal_of
from .workbench import _queue_ops

router = APIRouter(prefix="/automations", tags=["automations"])
APP_TASKS = {
    "daily-report": ("每日日报", "生成前一天的信息日报", "report_enabled"),
    "daily-video": ("日报自动出片", "日报生成后排入整期日报视频", "createhub_daily_auto"),
    "select-video": ("选题自动出片", "从日报挑选条目并排入视频队列", "createhub_autoselect_enabled"),
    "video-publish": ("视频自动发布", "按发布设置处理已批准的出片", "publish_enabled"),
}
SNAPSHOT_MAX_AGE = timedelta(seconds=75)
MAKER_UNIT = "infohub-create.timer"


class ToggleIn(BaseModel):
    enabled: bool


class HostResult(BaseModel):
    started_at: datetime
    ok: bool
    result: str = Field(max_length=500)


def _status_dir() -> Path:
    return Path(settings.data_dir) / "createhub" / "_status"


def _host_snapshot() -> tuple[list[dict], bool, str | None]:
    try:
        data = json.loads((_status_dir() / "local-automations.json").read_text(encoding="utf-8"))
        updated = datetime.fromisoformat(data["updated_at"])
        return data["items"], datetime.now(timezone.utc) - updated <= SNAPSHOT_MAX_AGE, data["updated_at"]
    except (OSError, ValueError, TypeError, KeyError):
        return [], False, None


def _require_runner(request: Request) -> None:
    if principal_of(request) != RUNNER:
        raise HTTPException(403, "此接口供宿主机助手使用")


def _with_jobs(items: list[dict], db: Session) -> list[dict]:
    stmt = select(OpsRequest).where(OpsRequest.action.in_((ops.AUTOMATION_SWITCH, "unit_set")))
    jobs = db.scalars(stmt.order_by(OpsRequest.id.desc()).limit(200))
    latest: dict[str, OpsRequest] = {}
    for job in jobs:
        data = ops.payload(job)
        if job.action == "unit_set":
            identifier = "video-engine" if data.get("unit") == MAKER_UNIT else None
        else:
            identifier = data.get("unit")
        if identifier:
            latest.setdefault(identifier, job)
    for item in items:
        job = latest.get(item["id"])
        item["pending"] = bool(job and job.status in ("pending", "running"))
        item["error"] = job.result if job and job.status == "failed" else None
    return items


@router.get("")
def get_automations(db: Session = Depends(get_db)) -> dict:
    tasks, online, updated = _host_snapshot()
    conf = runtime_settings.load(db)
    items = [
        {"id": key, "name": name, "description": desc, "kind": "infohub", "enabled": bool(conf.get(setting))}
        for key, (name, desc, setting) in APP_TASKS.items()
    ]
    items.insert(1, {
        "id": "video-engine", "name": "出片队列执行", "description": "处理 CreateHub 排队的视频任务",
        "kind": "infohub", "enabled": not (_status_dir() / "create.paused").exists(),
    })
    return {"host_online": online, "updated_at": updated, "items": _with_jobs([*tasks, *items], db)}


@router.put("/{automation_id}", status_code=202)
def toggle(automation_id: str, body: ToggleIn, db: Session = Depends(get_db)) -> dict:
    if automation_id in APP_TASKS:
        runtime_settings.save(db, {APP_TASKS[automation_id][2]: body.enabled})
        db.commit()
        return {"status": "done", "enabled": body.enabled}
    if automation_id == "video-engine":
        action, unit = "unit_set", MAKER_UNIT
    else:
        items, online, _ = _host_snapshot()
        if not any(item["id"] == automation_id for item in items):
            raise HTTPException(404, "没有这个本机自动化")
        if not online:
            raise HTTPException(503, "本机自动化助手暂时离线")
        action, unit = ops.AUTOMATION_SWITCH, automation_id

    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(83102028)"))
    rows = db.scalars(select(OpsRequest).where(OpsRequest.action == action, OpsRequest.status.in_(("pending", "running"))))
    for job in rows:
        payload = ops.payload(job)
        if payload.get("unit") != unit:
            continue
        if payload.get("on") == body.enabled:
            return {"id": job.id, "status": job.status}
        raise HTTPException(409, "上一条开关指令还在执行")
    job = _queue_ops(db, action, {"unit": unit, "on": body.enabled})
    db.commit()
    return {"id": job.id, "status": job.status}


@router.post("/host/claim")
def claim(request: Request, db: Session = Depends(get_db)) -> dict:
    _require_runner(request)
    job = ops.claim(db, only=frozenset({ops.AUTOMATION_SWITCH}))
    db.commit()
    return {"job": {"id": job.id, "started_at": job.started_at, **ops.payload(job)} if job else None}


@router.post("/host/{job_id}/result")
def complete(job_id: int, body: HostResult, request: Request, db: Session = Depends(get_db)) -> dict:
    _require_runner(request)
    job = db.scalar(select(OpsRequest).where(OpsRequest.id == job_id).with_for_update())
    if job is None or job.action != ops.AUTOMATION_SWITCH:
        raise HTTPException(404, "没有这个开关任务")
    if job.status != "running" or job.started_at != body.started_at:
        raise HTTPException(409, "开关任务已失效")
    ops.finish(db, job, body.ok, body.result)
    db.commit()
    return {"status": job.status}
