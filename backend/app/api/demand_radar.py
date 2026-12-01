"""Demand radar. The host runner collects public evidence and invokes Codex."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import OpsRequest
from ..services import ops
from ..services.auth import RUNNER
from .auth import principal_of

router = APIRouter(prefix="/demand-radar")
MODEL = "gpt-6.1-terra"
DAILY_INTERVAL = timedelta(days=1)


class Source(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    url: str = Field(pattern=r"^https://news\.ycombinator\.com/item\?id=[0-9]+$")
    published_at: datetime


class Opportunity(BaseModel):
    title: str = Field(min_length=1, max_length=90)
    audience: str = Field(min_length=1, max_length=120)
    demand: str = Field(min_length=1, max_length=240)
    opportunity: str = Field(min_length=1, max_length=240)
    validation: str = Field(min_length=1, max_length=200)
    sources: list[Source] = Field(min_length=1, max_length=3)


class Report(BaseModel):
    source_count: int = Field(ge=0, le=80)
    items: list[Opportunity] = Field(max_length=5)


class Result(BaseModel):
    started_at: datetime
    report: Report | None = None
    error: str = Field(default="", max_length=300)


def _latest(db: Session, *conditions) -> OpsRequest | None:
    return db.scalar(
        select(OpsRequest).where(OpsRequest.action == ops.DEMAND_RADAR, *conditions)
        .order_by(OpsRequest.id.desc()).limit(1)
    )


def _lock(db: Session) -> None:
    # Serialize the manual enqueue and the daily claim, including an empty queue.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(83102027)"))


def _create(db: Session) -> OpsRequest:
    job = OpsRequest(action=ops.DEMAND_RADAR, status="pending")
    db.add(job)
    db.flush()
    return job


def _runner(request: Request) -> None:
    if principal_of(request) != RUNNER:
        raise HTTPException(403, "此接口供需求雷达生成程序使用")


@router.get("")
def get_radar(db: Session = Depends(get_db)) -> dict:
    latest = _latest(db)
    completed = latest if latest and latest.status == "done" else _latest(db, OpsRequest.status == "done")
    return {
        "model": MODEL,
        "status": latest.status if latest else "idle",
        "error": latest.result if latest and latest.status == "failed" else None,
        "generated_at": completed.finished_at if completed else None,
        "report": Report.model_validate_json(completed.result) if completed else None,
    }


@router.post("/generate", status_code=202)
def generate(db: Session = Depends(get_db)) -> dict:
    _lock(db)
    job = _latest(db, OpsRequest.status.in_(("pending", "running"))) or _create(db)
    db.commit()
    return {"status": job.status}


@router.post("/claim")
def claim(request: Request, db: Session = Depends(get_db)) -> dict:
    _runner(request)
    _lock(db)
    now = datetime.now(timezone.utc)
    latest = _latest(db)
    if latest and latest.status == "running" and latest.started_at >= now - ops.STALE:
        return {"job": None}
    if not latest or (latest.status in ("done", "failed") and latest.finished_at <= now - DAILY_INTERVAL):
        _create(db)
    job = ops.claim(db, only=frozenset({ops.DEMAND_RADAR}))
    db.commit()
    return {"job": {"id": job.id, "started_at": job.started_at} if job else None}


@router.post("/{job_id}/result")
def complete(job_id: int, body: Result, request: Request, db: Session = Depends(get_db)) -> dict:
    _runner(request)
    _lock(db)
    job = db.get(OpsRequest, job_id)
    if job is None or job.action != ops.DEMAND_RADAR:
        raise HTTPException(404, "找不到这次生成任务")
    if job.status != "running" or job.started_at != body.started_at:
        raise HTTPException(409, "生成任务已失效")
    if body.report is None and not body.error:
        raise HTTPException(422, "缺少生成结果")
    if body.report is None:
        ops.finish(db, job, False, body.error)
    else:
        job.status = "done"
        job.result = body.report.model_dump_json()
        job.finished_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": job.status}
