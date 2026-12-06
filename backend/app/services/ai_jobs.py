"""外部 Agent：把一次模型调用交给用户自己机器上的 Codex / Claude Code（2026-12-06）。

InfoHub 只发任务、收结果，不集成也不碰这些 CLI 的凭据：
- 站点模型选成 api_style=external 的供应商（模型名 codex / claude / any）→ 全站任务，管理员的执行器来领；
- 用户在个人设置里把「AI 后端」选成「我自己的 Agent」→ 他本人触发的 AI 调用变成只给他自己执行器的任务。

接法：run_agent 用 pydantic_ai 的 FunctionModel 包一层（external_model），模型每「请求」一次就建一行
ai_jobs、等结果。PromptedOutput 的 JSON 约束、校验失败重试都还是 pydantic_ai 自己做，调用方一行不改。

执行器协议（api/ai_jobs.py）：GET /api/ai/jobs/next 长轮询领任务（顺带算心跳）→ 跑 → POST result / fail。
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import session_scope
from ..models import AIJob, AIRunner, User

KINDS = ("codex", "claude", "any")
ONLINE_WITHIN = timedelta(seconds=90)   # 执行器多久没来领任务算离线
LEASE = timedelta(minutes=10)           # 领走后多久没交、没续租，就放回去给别人领
CLAIM_WAIT = 120.0                      # 建好任务后最多等多久有人来领
MAX_ATTEMPTS = 3
DEFAULT_TIMEOUT = 600.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    # sqlite 读回来不带时区
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def norm_kind(kind: str | None) -> str:
    kind = (kind or "any").strip().lower()
    return kind if kind in KINDS else "any"


def parse_kinds(raw: str | None) -> list[str]:
    kinds = [norm_kind(k) for k in (raw or "any").split(",") if k.strip()]
    return sorted(set(kinds)) or ["any"]


def _kind_ok(runner_kinds: list[str], job_kind: str) -> bool:
    return job_kind == "any" or "any" in runner_kinds or job_kind in runner_kinds


# ------------------------------------------------------------------ 谁的任务、谁在线
def own_agent_kind(db: Session, user_id: int | None) -> str | None:
    """这个用户选了「我自己的 Agent」就返回执行器类型，否则 None。"""
    if not user_id:
        return None
    from . import user_preferences
    prefs = user_preferences.read(db, user_id)
    if prefs.get("ai_backend") != "my_agent":
        return None
    return norm_kind(prefs.get("ai_agent_kind"))


def runners_online(db: Session, assignee_id: int | None, kind: str = "any") -> list[AIRunner]:
    """能领 assignee 任务的在线执行器。全站任务（assignee 空）只有管理员的执行器能领。"""
    cutoff = _now() - ONLINE_WITHIN
    q = select(AIRunner).where(AIRunner.last_seen >= cutoff)
    if assignee_id is None:
        q = q.join(User, User.id == AIRunner.user_id).where(User.role == "admin", User.is_active.is_(True))
    else:
        q = q.where(AIRunner.user_id == assignee_id)
    return [r for r in db.scalars(q) if _kind_ok(parse_kinds(r.kinds), kind)]


def touch_runner(db: Session, user_id: int, name: str, kinds: list[str]) -> None:
    name = (name or "default").strip()[:80] or "default"
    row = db.scalar(select(AIRunner).where(AIRunner.user_id == user_id, AIRunner.name == name))
    if row is None:
        row = AIRunner(user_id=user_id, name=name)
        db.add(row)
    row.kinds = ",".join(kinds)[:80]
    row.last_seen = _now()
    db.flush()


# ------------------------------------------------------------------ 执行器这一侧
def _claimable(user: User, kinds: list[str]):
    mine = AIJob.assignee_id == user.id
    who = or_(mine, AIJob.assignee_id.is_(None)) if user.role == "admin" else mine
    kind = None if "any" in kinds else AIJob.runner_kind.in_([*kinds, "any"])
    conds = [who]
    if kind is not None:
        conds.append(kind)
    return conds


def requeue_stale(db: Session) -> None:
    """领走后租约过期的放回去；试过太多次的判失败。"""
    cutoff = _now() - LEASE
    for job in db.scalars(select(AIJob).where(AIJob.status == "running", AIJob.lease_at < cutoff)):
        if job.attempts >= MAX_ATTEMPTS:
            job.status, job.error, job.finished_at = "failed", "执行器多次领走后没有回传", _now()
        else:
            job.status, job.lease_at, job.runner_name = "pending", None, ""
    db.flush()


def claim(db: Session, user: User, kinds: list[str], runner: str) -> AIJob | None:
    requeue_stale(db)
    q = (select(AIJob).where(AIJob.status == "pending", *_claimable(user, kinds))
         .order_by(AIJob.id).limit(1))
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)
    job = db.scalar(q)
    if job is None:
        return None
    job.status, job.attempts, job.runner_name = "running", job.attempts + 1, runner[:80]
    job.lease_at = job.started_at = _now()
    db.flush()
    return job


def owned_running(db: Session, user: User, job_id: int) -> AIJob | None:
    job = db.get(AIJob, job_id)
    if job is None or job.status != "running":
        return None
    if job.assignee_id == user.id or (job.assignee_id is None and user.role == "admin"):
        return job
    return None


def job_out(job: AIJob, *, full: bool = True) -> dict:
    out = {
        "id": job.id, "purpose": job.purpose, "kind": job.runner_kind, "status": job.status,
        "attempts": job.attempts, "runner": job.runner_name, "error": job.error[:500],
        "site": job.assignee_id is None,
        "created_at": job.created_at, "started_at": job.started_at, "finished_at": job.finished_at,
    }
    if full:
        out.update({
            "instructions": job.instructions, "prompt": job.prompt,
            "output_schema": json.loads(job.output_schema) if job.output_schema else None,
            "lease_seconds": int(LEASE.total_seconds()),
        })
    return out


# ------------------------------------------------------------------ run_agent 这一侧
def _part_text(part) -> str:
    kind = type(part).__name__
    if kind == "RetryPromptPart":
        return "上一次的回答不合格，请按要求重新回答：\n" + part.model_response()
    content = getattr(part, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        return "\n".join(c for c in content if isinstance(c, str))
    return json.dumps(content, ensure_ascii=False, default=str) if content else ""


def transcript(messages) -> str:
    """pydantic_ai 的消息历史 → 一段纯文本提示。第一次就是用户提示本身；重试时带上上一次回答和错误。"""
    chunks: list[str] = []
    for msg in messages:
        if type(msg).__name__ == "ModelResponse":
            text = "".join(getattr(p, "content", "") for p in msg.parts if type(p).__name__ == "TextPart")
            if text:
                chunks.append("【你上一次的回答】\n" + text)
            continue
        for part in msg.parts:
            if type(part).__name__ == "SystemPromptPart":
                continue
            text = _part_text(part)
            if text:
                chunks.append(text)
    return "\n\n".join(chunks)


def create(*, owner_id: int | None, assignee_id: int | None, purpose: str, kind: str,
           instructions: str, prompt: str, schema: dict | None) -> int:
    with session_scope() as db:
        job = AIJob(owner_id=owner_id, assignee_id=assignee_id, purpose=purpose[:40], runner_kind=kind,
                    instructions=instructions or "", prompt=prompt,
                    output_schema=json.dumps(schema, ensure_ascii=False) if schema else None)
        db.add(job)
        db.flush()
        return job.id


def _finish(job_id: int, status: str, error: str) -> None:
    with session_scope() as db:
        job = db.get(AIJob, job_id)
        if job is not None and job.status in ("pending", "running"):
            job.status, job.error, job.finished_at = status, error, _now()


async def wait(job_id: int, timeout: float, poll: float = 1.0) -> str:
    """等任务结果。一直没人领、或总时间到了，判过期并抛 RuntimeError。"""
    started = time.monotonic()
    while True:
        with session_scope() as db:
            job = db.get(AIJob, job_id)
            status, result, error, claimed = job.status, job.result, job.error, job.attempts > 0
        if status == "done":
            return result or ""
        if status in ("failed", "expired"):
            raise RuntimeError(error or "外部 Agent 没有完成这个任务")
        waited = time.monotonic() - started
        if not claimed and waited > min(CLAIM_WAIT, timeout):
            _finish(job_id, "expired", "没有执行器来领")
            raise RuntimeError("外部 Agent 一直没来领任务（执行器在线吗？）")
        if waited > timeout:
            _finish(job_id, "expired", f"{int(timeout)} 秒内没有回传")
            raise RuntimeError(f"外部 Agent {int(timeout)} 秒内没有回传结果")
        await asyncio.sleep(poll)


def external_model(*, owner_id: int | None, assignee_id: int | None, purpose: str, kind: str,
                   timeout: float, poll: float = 1.0):
    """给 agent.run 用的模型：每次请求 = 一个 ai_jobs 任务。"""
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    async def call(messages, info) -> ModelResponse:
        obj = getattr(info.model_request_parameters, "output_object", None)
        job_id = create(owner_id=owner_id, assignee_id=assignee_id, purpose=purpose, kind=kind,
                        instructions=info.instructions or "", prompt=transcript(messages),
                        schema=getattr(obj, "json_schema", None))
        text = await wait(job_id, timeout, poll)
        return ModelResponse(parts=[TextPart(text)], model_name=f"external/{kind}")

    return FunctionModel(call, model_name=f"external-{kind}")
