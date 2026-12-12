"""插件接口（2026-12-06）。见 app/plugins/__init__.py。

- 列表、详情：网页按「启用 + 能力层级」过滤；令牌请求只看得到「对外开放」的。
- 开关、建 / 改 / 删数据插件：管理员。
- 数据条目（items）和触发请求（requests）：每个插件都能用，数据插件全靠它们。
  外部工具（管理员的令牌，权限勾「插件」）往 items 推数据、领 requests；页面展示 items、发起 trigger。
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import plugins as registry
from ..db import get_db, session_scope
from ..models import AIProvider, PluginItem, PluginRequest, PluginState
from .auth import principal_of

router = APIRouter(prefix="/plugins", tags=["plugins"])

SLUG = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
MAX_HTML = 500_000
MAX_DATA = 200_000
REQUIRES = {"ai": "AI 模型或外部 Agent", "browser": "浏览器容器", "host": "宿主机执行器", "external": "外部服务"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _admin(request: Request) -> None:
    if not getattr(principal_of(request), "is_admin", False):
        raise HTTPException(403, "只有管理员能管理插件")


def _custom_row(db: Session, plugin_id: str) -> PluginState | None:
    row = db.get(PluginState, plugin_id)
    return row if row is not None and row.custom else None


def _ai_ready(db: Session) -> bool:
    return bool(db.scalar(select(AIProvider.id).where(AIProvider.enabled.is_(True)).limit(1)))


def _describe(db: Session, plugin_id: str, *, admin: bool) -> dict | None:
    st = registry.state(plugin_id, db)
    plugin = registry.registry().get(plugin_id)
    if plugin is not None:
        out = {
            "id": plugin.id, "name": plugin.name, "description": plugin.description, "icon": plugin.icon,
            "level": plugin.level, "custom": False, "page": plugin.page, "settings": plugin.settings,
            "requires": [{"id": r, "label": REQUIRES.get(r, r),
                          "ok": _ai_ready(db) if r == "ai" else None} for r in plugin.requires],
            "installed": registry.installed(plugin), "read_path": plugin.read_path,
            "actions": {k: {"method": a.method, "path": a.path, "description": a.description}
                        for k, a in plugin.actions.items()},
            "usage": plugin.usage,
        }
    else:
        row = db.get(PluginState, plugin_id)
        if row is None or not row.custom:
            return None
        out = {
            "id": row.id, "name": row.name, "description": row.description, "icon": row.icon or "🧩",
            "level": row.level, "custom": True, "page": f"plugin:{row.id}", "settings": None, "requires": [],
            "installed": True, "read_path": f"/api/plugins/{row.id}/items",
            "actions": {"trigger": {"method": "POST", "path": f"/api/plugins/{row.id}/trigger",
                                    "description": "发起一次触发请求，body {\"action\": \"run\", \"payload\": {}}"}},
            "usage": "plugin_read 返回最近的数据条目；plugin_action trigger 让外部工具做一次。",
        }
    out.update({"enabled": st["enabled"], "exposed": st["exposed"]})
    if admin:
        out["config"] = st.get("config") or {}
    return out


def _all_ids(db: Session) -> list[str]:
    ids = list(registry.registry())
    ids += [r.id for r in db.scalars(select(PluginState).where(PluginState.custom.is_(True)).order_by(PluginState.updated_at))]
    return ids


def _visible(request: Request, info: dict | None) -> bool:
    if info is None or not info["enabled"] or not info["installed"]:
        return False
    if registry.is_token_request(request) and not info["exposed"]:
        return False
    return registry.level_ok(info["level"], principal_of(request))


def _usable(request: Request, db: Session, plugin_id: str) -> dict:
    """这个人现在能用这个插件吗（启用、层级、令牌要对外开放）。不能就 404。"""
    principal = principal_of(request)
    info = _describe(db, plugin_id, admin=getattr(principal, "is_admin", False))
    if not _visible(request, info):
        raise HTTPException(404, "没有这个插件，或它没启用 / 没对外开放")
    return info


@router.get("", summary="插件列表")
def list_plugins(request: Request, all: bool = False, db: Session = Depends(get_db)) -> dict:
    principal = principal_of(request)
    admin = getattr(principal, "is_admin", False)
    infos = [_describe(db, pid, admin=admin) for pid in _all_ids(db)]
    if all and admin and not registry.is_token_request(request):
        return {"plugins": [i for i in infos if i]}
    return {"plugins": [i for i in infos if _visible(request, i)]}


@router.get("/{plugin_id}", summary="一个插件的详情（数据插件带 HTML 页面）")
def get_plugin(plugin_id: str, request: Request, db: Session = Depends(get_db)) -> dict:
    info = _usable(request, db, plugin_id)
    row = _custom_row(db, plugin_id)
    if row is not None:
        info["html"] = row.html
    return info


class StateIn(BaseModel):
    enabled: bool | None = None
    exposed: bool | None = None
    config: dict[str, Any] | None = None


@router.put("/{plugin_id}", summary="开关插件 / 对外开放 / 改配置")
def set_state(plugin_id: str, body: StateIn, request: Request, db: Session = Depends(get_db)) -> dict:
    _admin(request)
    row = db.get(PluginState, plugin_id)
    if row is None:
        plugin = registry.registry().get(plugin_id)
        if plugin is None:
            raise HTTPException(404, "没有这个插件")
        current = registry.state(plugin_id, db)
        row = PluginState(id=plugin_id, enabled=current["enabled"], exposed=False, config="{}")
        db.add(row)
    if body.enabled is not None:
        row.enabled = body.enabled
    if body.exposed is not None:
        row.exposed = body.exposed
    if body.config is not None:
        text = json.dumps(body.config, ensure_ascii=False)
        if len(text) > MAX_DATA:
            raise HTTPException(413, "配置太大")
        row.config = text
    db.commit()
    registry.invalidate()
    return _describe(db, plugin_id, admin=True)


class CustomIn(BaseModel):
    id: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)
    icon: str = Field(default="🧩", max_length=16)
    level: str = "admin"
    html: str = Field(default="", max_length=MAX_HTML)
    exposed: bool = False


class CustomPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=300)
    icon: str | None = Field(default=None, max_length=16)
    level: str | None = None
    html: str | None = Field(default=None, max_length=MAX_HTML)


def _check_level(level: str) -> str:
    if level not in registry.LEVELS:
        raise HTTPException(422, "level 只能是 user / creator / admin")
    return level


@router.post("", status_code=201, summary="新建数据插件（HTML 页面 + 数据条目）")
def create_custom(body: CustomIn, request: Request, db: Session = Depends(get_db)) -> dict:
    _admin(request)
    if not SLUG.fullmatch(body.id) or body.id in registry.registry():
        raise HTTPException(422, "id 用小写字母开头的 2–40 位字母、数字、- 或 _，且不能和内置插件重名")
    if db.get(PluginState, body.id) is not None:
        raise HTTPException(409, "这个 id 已经有了")
    db.add(PluginState(id=body.id, enabled=True, exposed=body.exposed, custom=True, name=body.name.strip(),
                       description=body.description.strip(), icon=body.icon.strip() or "🧩",
                       level=_check_level(body.level), html=body.html, config="{}"))
    db.commit()
    registry.invalidate()
    return _describe(db, body.id, admin=True)


@router.patch("/{plugin_id}/custom", summary="修改数据插件")
def update_custom(plugin_id: str, body: CustomPatch, request: Request, db: Session = Depends(get_db)) -> dict:
    _admin(request)
    row = _custom_row(db, plugin_id)
    if row is None:
        raise HTTPException(404, "没有这个数据插件")
    for key in ("name", "description", "icon", "html"):
        value = getattr(body, key)
        if value is not None:
            setattr(row, key, value.strip() if key != "html" else value)
    if body.level is not None:
        row.level = _check_level(body.level)
    db.commit()
    registry.invalidate()
    return _describe(db, plugin_id, admin=True)


@router.delete("/{plugin_id}", status_code=204, summary="删除数据插件（连同它的数据）")
def delete_custom(plugin_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    _admin(request)
    row = _custom_row(db, plugin_id)
    if row is None:
        raise HTTPException(404, "只能删数据插件；内置插件请关掉")
    db.execute(delete(PluginItem).where(PluginItem.plugin_id == plugin_id))
    db.execute(delete(PluginRequest).where(PluginRequest.plugin_id == plugin_id))
    db.delete(row)
    db.commit()
    registry.invalidate()
    return Response(status_code=204)


# ------------------------------------------------------------------ 数据条目
def _item_out(row: PluginItem) -> dict:
    try:
        data = json.loads(row.data or "{}")
    except ValueError:
        data = {}
    return {"key": row.key, "title": row.title, "data": data, "created_at": row.created_at, "updated_at": row.updated_at}


@router.get("/{plugin_id}/items", summary="插件的数据条目（新的在前）")
def list_items(plugin_id: str, request: Request, limit: int = Query(50, ge=1, le=500),
               db: Session = Depends(get_db)) -> dict:
    _usable(request, db, plugin_id)
    rows = db.scalars(select(PluginItem).where(PluginItem.plugin_id == plugin_id)
                      .order_by(PluginItem.updated_at.desc(), PluginItem.id.desc()).limit(limit))
    return {"items": [_item_out(r) for r in rows]}


class ItemIn(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    title: str = Field(default="", max_length=300)
    data: Any = None


class ItemsIn(BaseModel):
    items: list[ItemIn] = Field(min_length=1, max_length=200)
    # 推完只留最新的 N 条（0 = 不清理）
    keep: int = Field(default=0, ge=0, le=10000)


def _exists(db: Session, plugin_id: str) -> None:
    if plugin_id not in registry.registry() and _custom_row(db, plugin_id) is None:
        raise HTTPException(404, "没有这个插件")


@router.post("/{plugin_id}/items", summary="推送数据条目（同 key 覆盖）")
def push_items(plugin_id: str, body: ItemsIn, request: Request, db: Session = Depends(get_db)) -> dict:
    _admin(request)
    _exists(db, plugin_id)
    saved = 0
    for item in body.items:
        text = json.dumps(item.data if item.data is not None else {}, ensure_ascii=False, default=str)
        if len(text) > MAX_DATA:
            raise HTTPException(413, f"条目 {item.key} 太大")
        row = db.scalar(select(PluginItem).where(PluginItem.plugin_id == plugin_id, PluginItem.key == item.key))
        if row is None:
            row = PluginItem(plugin_id=plugin_id, key=item.key)
            db.add(row)
        row.title, row.data, row.updated_at = item.title, text, _now()
        saved += 1
    db.flush()
    if body.keep:
        stale = db.scalars(select(PluginItem.id).where(PluginItem.plugin_id == plugin_id)
                           .order_by(PluginItem.updated_at.desc(), PluginItem.id.desc()).offset(body.keep)).all()
        if stale:
            db.execute(delete(PluginItem).where(PluginItem.id.in_(stale)))
    db.commit()
    # 有的数据插件背后是个订阅模块（比如 Telegram 汇总）：把新数据同步成它的文章。出错不影响上面已经存好的数据。
    try:
        from ..services import telegram_summary
        telegram_summary.on_plugin_items(db, plugin_id, body.items)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        logging.getLogger(__name__).exception("mirroring plugin items into a subscription failed")
    return {"saved": saved}


@router.delete("/{plugin_id}/items/{key}", status_code=204, summary="删一个数据条目")
def delete_item(plugin_id: str, key: str, request: Request, db: Session = Depends(get_db)) -> Response:
    _admin(request)
    db.execute(delete(PluginItem).where(PluginItem.plugin_id == plugin_id, PluginItem.key == key))
    db.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------ 触发请求
def _request_out(row: PluginRequest) -> dict:
    try:
        payload = json.loads(row.payload or "{}")
    except ValueError:
        payload = {}
    return {"id": row.id, "plugin_id": row.plugin_id, "action": row.action, "payload": payload, "status": row.status,
            "result": row.result, "created_at": row.created_at, "finished_at": row.finished_at}


class TriggerIn(BaseModel):
    action: str = Field(default="run", min_length=1, max_length=60)
    payload: Any = None


@router.post("/{plugin_id}/trigger", status_code=202, summary="发起一次触发请求（外部工具来领）")
def trigger(plugin_id: str, body: TriggerIn, request: Request, db: Session = Depends(get_db)) -> dict:
    _usable(request, db, plugin_id)
    busy = db.scalar(select(PluginRequest.id).where(PluginRequest.plugin_id == plugin_id,
                                                    PluginRequest.action == body.action,
                                                    PluginRequest.status.in_(("pending", "running"))).limit(1))
    if busy:
        return _request_out(db.get(PluginRequest, busy))
    text = json.dumps(body.payload if body.payload is not None else {}, ensure_ascii=False, default=str)
    if len(text) > MAX_DATA:
        raise HTTPException(413, "payload 太大")
    row = PluginRequest(plugin_id=plugin_id, action=body.action, payload=text,
                        requested_by=principal_of(request).user_id)
    db.add(row)
    db.commit()
    return _request_out(row)


@router.get("/{plugin_id}/requests", summary="最近的触发请求")
def list_requests(plugin_id: str, request: Request, db: Session = Depends(get_db)) -> dict:
    _usable(request, db, plugin_id)
    rows = db.scalars(select(PluginRequest).where(PluginRequest.plugin_id == plugin_id)
                      .order_by(PluginRequest.id.desc()).limit(20))
    return {"requests": [_request_out(r) for r in rows]}


@router.get("/{plugin_id}/requests/next", summary="外部工具领一个触发请求（长轮询）")
def next_request(plugin_id: str, request: Request, response: Response, wait: int = Query(0, ge=0, le=55),
                 db: Session = Depends(get_db)) -> Any:
    _admin(request)
    _exists(db, plugin_id)
    db.close()
    deadline = time.monotonic() + wait
    while True:
        with session_scope() as s:
            q = (select(PluginRequest).where(PluginRequest.plugin_id == plugin_id, PluginRequest.status == "pending")
                 .order_by(PluginRequest.id).limit(1))
            if s.get_bind().dialect.name == "postgresql":
                q = q.with_for_update(skip_locked=True)
            row = s.scalar(q)
            if row is not None:
                row.status, row.started_at = "running", _now()
                s.flush()
                return _request_out(row)
        if time.monotonic() >= deadline:
            response.status_code = 204
            return None
        time.sleep(1)


class RequestResult(BaseModel):
    ok: bool = True
    result: Any = None


@router.post("/requests/{request_id}/result", summary="外部工具交回触发请求的结果")
def finish_request(request_id: int, body: RequestResult, request: Request, db: Session = Depends(get_db)) -> dict:
    _admin(request)
    row = db.get(PluginRequest, request_id)
    if row is None or row.status not in ("pending", "running"):
        raise HTTPException(404, "没有这个进行中的请求")
    text = body.result if isinstance(body.result, str) else json.dumps(body.result, ensure_ascii=False, default=str)
    row.status, row.result, row.finished_at = ("done" if body.ok else "failed"), (text or "")[:MAX_DATA], _now()
    db.commit()
    return _request_out(row)
