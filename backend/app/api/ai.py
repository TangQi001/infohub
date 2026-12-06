"""AI 供应商和用量（M4，2026-10-09）。全部只给管理员：成员不在 services/auth.MEMBER_ROUTES 里。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, Request
from pydantic import BaseModel, Field
from pydantic_ai import Agent
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AIProvider, AIUsage, User, CreateTask, CreateTaskStatus
from ..config import settings
from ..services import assets
from .auth import principal_of
from pathlib import Path
from ..services.agents import registry

router = APIRouter(prefix="/ai")


def _mask(key: str) -> str:
    return f"…{key[-4:]}" if len(key) > 8 else ("已填" if key else "")


def _out(p: AIProvider) -> dict:
    try:
        models = json.loads(p.models or "[]")
    except ValueError:
        models = []
    return {
        "id": p.id, "name": p.name, "base_url": p.base_url, "api_style": p.api_style,
        # key 只回末四位：页面上看得出填没填、填的是哪把，拿不到整把。
        "api_key": _mask(p.api_key or ""), "has_key": bool(p.api_key),
        "pricing": json.loads(p.pricing or "{}"),
        "models": models, "enabled": p.enabled, "use_proxy": p.use_proxy, "note": p.note,
    }


class ModelPrice(BaseModel):
    input: float = Field(ge=0, allow_inf_nan=False)
    output: float = Field(ge=0, allow_inf_nan=False)


class ProviderIn(BaseModel):
    pricing: dict[str, ModelPrice] = Field(default_factory=dict)
    name: str = Field(min_length=1, max_length=60)
    # 外部 Agent（api_style=external）不填地址。
    base_url: str = Field(default="", max_length=500)
    api_key: str = Field(default="", max_length=2000)
    api_style: str = "chat"
    models: list[str] = Field(default_factory=list)
    enabled: bool = True
    use_proxy: bool = True
    note: str = Field(default="", max_length=2000)


class ProviderPatch(BaseModel):
    pricing: dict[str, ModelPrice] | None = None
    base_url: str | None = Field(default=None, max_length=500)
    # 不给 = 不改；给空串 = 清掉。
    api_key: str | None = Field(default=None, max_length=2000)
    api_style: str | None = None
    models: list[str] | None = None
    enabled: bool | None = None
    use_proxy: bool | None = None
    note: str | None = Field(default=None, max_length=2000)


def _check_style(style: str) -> str:
    if style not in registry.API_STYLES:
        raise HTTPException(400, f"api_style 只能是 {' / '.join(registry.API_STYLES)}")
    return style


def _clean_models(models: list[str]) -> str:
    seen: list[str] = []
    for m in models:
        m = str(m).strip()
        if m and m not in seen:
            seen.append(m[:160])
    return json.dumps(seen, ensure_ascii=False)


@router.get("/providers")
def list_providers(db: Session = Depends(get_db)) -> list[dict]:
    return [_out(p) for p in db.execute(select(AIProvider).order_by(AIProvider.id)).scalars()]


@router.post("/providers", status_code=201)
def create_provider(body: ProviderIn, db: Session = Depends(get_db)) -> dict:
    name = body.name.strip()
    if "/" in name:
        raise HTTPException(400, "供应商名里不能有斜杠（模型写成「供应商名/模型名」，斜杠是分隔符）")
    if registry.provider_by_name(db, name):
        raise HTTPException(409, "这个名字已经有了")
    if body.api_style != registry.EXTERNAL and len(body.base_url.strip()) < 8:
        raise HTTPException(422, "填接口地址（外部 Agent 才可以不填）")
    p = AIProvider(
        name=name, base_url=body.base_url.strip().rstrip("/"), api_key=body.api_key.strip(),
        pricing=json.dumps({k: v.model_dump() for k, v in body.pricing.items()}),
        api_style=_check_style(body.api_style), models=_clean_models(body.models),
        enabled=body.enabled, use_proxy=body.use_proxy, note=body.note,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return _out(p)


@router.patch("/providers/{pid}")
def update_provider(pid: int, body: ProviderPatch, db: Session = Depends(get_db)) -> dict:
    p = db.get(AIProvider, pid)
    if p is None:
        raise HTTPException(404, "没有这个供应商")
    if body.base_url is not None:
        p.base_url = body.base_url.strip().rstrip("/")
    if body.pricing is not None:
        p.pricing = json.dumps({k: v.model_dump() for k, v in body.pricing.items()})
    if body.api_key is not None:
        p.api_key = body.api_key.strip()
    if body.api_style is not None:
        p.api_style = _check_style(body.api_style)
    if body.models is not None:
        p.models = _clean_models(body.models)
    for k in ("enabled", "use_proxy", "note"):
        v = getattr(body, k)
        if v is not None:
            setattr(p, k, v)
    db.commit()
    db.refresh(p)
    return _out(p)


@router.delete("/providers/{pid}", status_code=204)
def delete_provider(pid: int, db: Session = Depends(get_db)) -> Response:
    p = db.get(AIProvider, pid)
    if p is None:
        raise HTTPException(404, "没有这个供应商")
    db.delete(p)
    db.commit()
    return Response(status_code=204)


@router.post("/providers/import-pi")
def import_pi(body: dict, db: Session = Depends(get_db)) -> dict:
    """请求体就是 pi 的 ~/.pi/agent/models.json 原文。宿主机上 `python3 ops/import_pi_models.py` 会替你发。"""
    try:
        result = registry.import_pi_models(db, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    db.commit()
    return result


class TestIn(BaseModel):
    model: str = Field(min_length=3, max_length=200)


_ping = Agent(instructions="只回答两个字：通了")


@router.post("/test")
def test_model(body: TestIn, db: Session = Depends(get_db)) -> dict:
    """拿一个「供应商名/模型名」发一句话，看通不通、多久回来。要花一次很小的调用。"""
    started = datetime.now(timezone.utc)
    try:
        r = registry.run_agent(db, _ping, "测试连通", spec=body.model, purpose="test", timeout=60)
    except registry.ModelUnavailable as exc:
        return {"ok": False, "error": str(exc)}
    took = (datetime.now(timezone.utc) - started).total_seconds()
    return {"ok": True, "reply": str(r.output)[:200], "seconds": round(took, 1)}


@router.get("/usage")
def usage_summary(request: Request, days: int = 7, db: Session = Depends(get_db)) -> dict:
    days = max(1, min(days, 90))
    principal = principal_of(request)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    scope = [AIUsage.created_at >= since]
    if not principal.is_admin:
        scope.append(AIUsage.owner_id == principal.user_id)
    by_purpose = db.execute(
        select(AIUsage.purpose, AIUsage.model, func.count(), func.sum(AIUsage.input_tokens),
               func.sum(AIUsage.output_tokens), func.sum(case((AIUsage.ok.is_(False), 1), else_=0)),
               func.sum(AIUsage.cost_usd), func.sum(case((AIUsage.cost_usd.is_(None), 1), else_=0)))
        .where(*scope).group_by(AIUsage.purpose, AIUsage.model).order_by(func.count().desc())).all()
    by_user = db.execute(
        select(AIUsage.owner_id, func.count(), func.sum(AIUsage.input_tokens), func.sum(AIUsage.output_tokens),
               func.sum(AIUsage.cost_usd), func.sum(case((AIUsage.cost_usd.is_(None), 1), else_=0)))
        .where(*scope).group_by(AIUsage.owner_id)).all()
    users = db.execute(select(User) if principal.is_admin else select(User).where(User.id == principal.user_id)).scalars()
    names = {u.id: u.username for u in users}
    task_stmt = select(CreateTask)
    if not principal.is_admin:
        task_stmt = task_stmt.where(CreateTask.owner_id == principal.user_id)
    tasks = list(db.execute(task_stmt).scalars())
    owners = set(names) | {t.owner_id for t in tasks} | {u[0] for u in by_user}
    if principal.is_admin:
        owners.add(None)
    storage = {uid: 0 for uid in owners}
    for task in tasks:
        if task.video_path:
            try:
                storage[task.owner_id] = storage.get(task.owner_id, 0) + assets.video_path(
                    Path(settings.data_dir) / "createhub", task.slug, task.owner_id).stat().st_size
            except (OSError, ValueError):
                pass
    for pack in assets.pack_dirs(Path(settings.data_dir) / "uploads"):
        try:
            uid = json.loads((pack / "meta.json").read_text()).get("owner_id")
            if uid in owners:
                storage[uid] += sum(f.stat().st_size for f in (pack / "files").glob("*") if f.is_file())
        except (OSError, ValueError):
            continue
    costs = {u[0]: u for u in by_user}
    rows = []
    for uid in sorted(owners, key=lambda v: v or 0):
        c = costs.get(uid, (uid, 0, 0, 0, None, 0))
        mine = [t for t in tasks if t.owner_id == uid]
        rows.append({"owner_id": uid, "username": names.get(uid, "系统" if uid is None else f"用户 {uid}"),
                     "calls": c[1], "input_tokens": int(c[2] or 0), "output_tokens": int(c[3] or 0),
                     "cost_usd": c[4], "unpriced_calls": int(c[5] or 0),
                     "videos": sum(t.status is CreateTaskStatus.ready for t in mine),
                     "queued_in_period": sum(t.requested_at >= since for t in mine), "storage_bytes": storage.get(uid, 0)})
    return {"days": days,
            "by_purpose": [{"purpose": p, "model": m, "calls": c, "input_tokens": int(i or 0),
                            "output_tokens": int(o or 0), "failed": int(f or 0), "cost_usd": cost,
                            "unpriced_calls": int(unpriced or 0)} for p, m, c, i, o, f, cost, unpriced in by_purpose],
            "by_user": rows}
