"""外部 Agent 执行器接口（2026-12-06）。见 services/ai_jobs.py。

任何登录用户都能用（令牌 scope 是 ai_worker）：执行器只领得到令牌主人自己的任务；
管理员的执行器另外领全站任务（站点模型选了「外部 Agent」时的日报、翻译、痛点……）。
"""
from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db, session_scope
from ..models import AIJob, AIRunner, User
from ..services import ai_jobs
from .auth import principal_of

router = APIRouter(prefix="/ai", tags=["ai-jobs"])

MAX_RESULT = 2_000_000


def _user(request: Request, db: Session) -> User:
    uid = principal_of(request).user_id
    user = db.get(User, uid) if uid else None
    if user is None or not user.is_active:
        raise HTTPException(403, "外部 Agent 要用账号的令牌（权限勾「外部 Agent 执行器」）")
    return user


@router.get("/jobs/next", summary="执行器领一个 AI 任务（长轮询）")
def next_job(
    request: Request,
    response: Response,
    wait: int = Query(25, ge=0, le=55),
    kinds: str = Query("any", max_length=80),
    runner: str = Query("default", max_length=80),
    db: Session = Depends(get_db),
) -> Any:
    uid = _user(request, db).id
    db.close()
    kind_list = ai_jobs.parse_kinds(kinds)
    deadline = time.monotonic() + wait
    while True:
        with session_scope() as s:
            user = s.get(User, uid)
            ai_jobs.touch_runner(s, uid, runner, kind_list)
            job = ai_jobs.claim(s, user, kind_list, runner)
            if job is not None:
                return ai_jobs.job_out(job)
        if time.monotonic() >= deadline:
            response.status_code = 204
            return None
        time.sleep(1)


class ResultIn(BaseModel):
    # 文本答案；给的是对象/数组也行，原样转成 JSON 文本交回去校验。
    output: Any = None
    text: str | None = Field(default=None, max_length=MAX_RESULT)


class FailIn(BaseModel):
    error: str = Field(default="执行器报告失败", max_length=4000)


def _running(request: Request, db: Session, job_id: int) -> AIJob:
    job = ai_jobs.owned_running(db, _user(request, db), job_id)
    if job is None:
        raise HTTPException(404, "没有这个进行中的任务（可能已超时被收回）")
    return job


@router.post("/jobs/{job_id}/result", summary="执行器交回 AI 任务结果")
def submit_result(job_id: int, body: ResultIn, request: Request, db: Session = Depends(get_db)) -> dict:
    job = _running(request, db, job_id)
    text = body.text if body.text is not None else (
        body.output if isinstance(body.output, str) else json.dumps(body.output, ensure_ascii=False))
    if not text or not str(text).strip():
        raise HTTPException(422, "结果是空的")
    if len(text) > MAX_RESULT:
        raise HTTPException(413, "结果太长")
    job.result, job.status, job.finished_at = str(text), "done", ai_jobs._now()
    db.commit()
    return {"ok": True}


@router.post("/jobs/{job_id}/fail", summary="执行器报告 AI 任务失败")
def submit_failure(job_id: int, body: FailIn, request: Request, db: Session = Depends(get_db)) -> dict:
    job = _running(request, db, job_id)
    job.status, job.error, job.finished_at = "failed", body.error.strip()[:4000], ai_jobs._now()
    db.commit()
    return {"ok": True}


@router.post("/jobs/{job_id}/lease", summary="执行器续租（跑得久的任务）")
def renew_lease(job_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    job = _running(request, db, job_id)
    job.lease_at = ai_jobs._now()
    db.commit()
    return {"ok": True, "lease_seconds": int(ai_jobs.LEASE.total_seconds())}


@router.get("/jobs", summary="我的外部 Agent：在线执行器和最近任务")
def my_jobs(request: Request, db: Session = Depends(get_db)) -> dict:
    user = _user(request, db)
    admin = user.role == "admin"
    who = or_(AIJob.assignee_id == user.id, AIJob.assignee_id.is_(None)) if admin else AIJob.assignee_id == user.id
    jobs = db.scalars(select(AIJob).where(who).order_by(AIJob.id.desc()).limit(30)).all()
    cutoff = ai_jobs._now() - ai_jobs.ONLINE_WITHIN
    runners = db.scalars(select(AIRunner).where(AIRunner.user_id == user.id).order_by(AIRunner.last_seen.desc())).all()
    return {
        "backend": "my_agent" if ai_jobs.own_agent_kind(db, user.id) else "site",
        "runners": [{"id": r.id, "name": r.name, "kinds": ai_jobs.parse_kinds(r.kinds), "last_seen": r.last_seen,
                     "online": ai_jobs._aware(r.last_seen) >= cutoff} for r in runners],
        "jobs": [ai_jobs.job_out(j, full=False) for j in jobs],
    }


@router.delete("/runners/{runner_id}", status_code=204, summary="删掉一个执行器记录")
def forget_runner(runner_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    user = _user(request, db)
    row = db.get(AIRunner, runner_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "没有这个执行器")
    db.delete(row)
    db.commit()
    return Response(status_code=204)
