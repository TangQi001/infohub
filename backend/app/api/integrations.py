"""Per-user bearer tokens (Agent / MCP) and scoped discovery. Non-admins mint tokens only from the App."""
from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import IntegrationToken
from ..services import api_tokens
from .auth import principal_of

router = APIRouter(prefix="/integrations/api", tags=["integration"])


# 带这些标记的 User-Agent 算 App 客户端（Android 壳在 UA 末尾加 InfoHubAndroid/<版本>）。
APP_UA_MARKERS = ("InfoHubAndroid/", "InfoHubDesktop/")


def is_app_client(request: Request) -> bool:
    ua = request.headers.get("user-agent") or ""
    return any(m in ua for m in APP_UA_MARKERS)


def _owner(request: Request, *, creating: bool = False) -> int:
    """令牌的主人：登录着的用户本人（令牌不能管令牌）。

    普通用户的 Agent 令牌只在 App 里发（产品边界：网站不放出 MCP）。UA 能伪造，所以这不是安全边界——
    安全靠令牌只能做主人本来能做的事（api/auth.require_access）。
    """
    principal = principal_of(request)
    if principal.user_id is None or getattr(request.state, "integration_scopes", None) is not None:
        raise HTTPException(403, "请登录后管理 Agent 令牌")
    if creating and not principal.is_admin and not is_app_client(request):
        raise HTTPException(403, "Agent 令牌请在 InfoHub App 里生成")
    return principal.user_id


def _out(row: IntegrationToken) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "scopes": row.scopes.split(),
        "created_at": row.created_at,
        "expires_at": row.expires_at,
    }


@router.get("/tokens")
def list_tokens(request: Request, db: Session = Depends(get_db)) -> dict:
    owner_id = _owner(request)
    rows = db.scalars(select(IntegrationToken).where(IntegrationToken.user_id == owner_id).order_by(IntegrationToken.id.desc()))
    return {"tokens": [_out(row) for row in rows]}


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: set[str] = Field(min_length=1, max_length=len(api_tokens.SCOPES))
    days: int = Field(default=90, ge=1, le=365)


@router.post("/tokens", status_code=201)
def create_token(body: TokenIn, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    owner_id = _owner(request, creating=True)
    if not body.name.strip() or body.scopes - api_tokens.SCOPES.keys():
        raise HTTPException(422, "名称或权限无效")
    secret = api_tokens.PREFIX + secrets.token_urlsafe(32)
    row = IntegrationToken(
        user_id=owner_id, name=body.name.strip(), scopes=" ".join(sorted(body.scopes)),
        token_hash=api_tokens.digest(secret), expires_at=datetime.now(timezone.utc) + timedelta(days=body.days),
    )
    db.add(row)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {**_out(row), "token": secret}


@router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(token_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    owner_id = _owner(request)
    row = db.get(IntegrationToken, token_id)
    if row is None or row.user_id != owner_id:
        raise HTTPException(404, "没有此令牌")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


def _scopes(request: Request) -> frozenset[str]:
    return getattr(request.state, "integration_scopes", frozenset(api_tokens.SCOPES))


@router.get("/catalog")
def catalog(request: Request) -> dict:
    scopes = _scopes(request)
    return {
        "auth": "Authorization: Bearer <token>",
        "openapi": "/api/integrations/api/openapi.json",
        "scopes": [
            {"id": key, "label": label, "description": desc} for key, (label, desc) in api_tokens.SCOPES.items()
            if key in scopes
        ],
        "mcp": "/api/mcp",
        "endpoints": api_tokens.catalog(scopes, request.app, getattr(request.state, "principal", None)),
    }


@router.get("/mcp-tools")
def mcp_tools(request: Request) -> dict:
    """MCP 和 AI 助手共用的工具清单（按当前令牌的权限过滤）。"""
    from ..services import hub_tools
    scopes = _scopes(request)
    level = hub_tools.level_of(getattr(request.state, "principal", None))
    return {"endpoint": "/api/mcp", "tools": [t.describe() for t in hub_tools.visible(scopes, level)]}


PROXY_BODIES: dict[str, dict] = {}
# oss:private-begin
PROXY_BODIES = {
    "/api/publishhub/upload": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["files"],
        "properties": {"files": {"type": "array", "items": {"type": "string", "format": "binary"}}},
    }}},
    "/api/publishhub/jobs": {"application/json": {"schema": {
        "type": "object", "required": ["targets"],
        "properties": {
            "title": {"type": "string"},
            "desc": {"type": "string"},
            "topics": {"type": "string"},
            "media_kind": {"type": "string", "enum": ["video", "images", "text"], "default": "video"},
            "media_paths": {
                "type": "array", "items": {"type": "string"},
                "description": "使用上传接口返回的文件路径。",
            },
            "targets": {"type": "array", "minItems": 1, "items": {
                "type": "object", "required": ["platform", "account_ref"],
                "properties": {"platform": {"type": "string"}, "account_ref": {"type": "string"}},
            }},
            "scheduled_at": {"type": "string", "format": "date-time"},
            "options": {"type": "object"},
        },
    }}},
}
# oss:private-end


@router.get("/openapi.json")
def openapi(request: Request) -> dict:
    source = request.app.openapi()
    paths: dict = {}
    for row in api_tokens.catalog(_scopes(request), request.app, getattr(request.state, "principal", None)):
        method, path = row["method"].lower(), row["path"]
        operation = source["paths"].get(path, {}).get(method)
        if operation is None:
            parameters = [
                {"name": name, "in": "path", "required": True, "schema": {"type": "integer"}}
                for name in re.findall(r"\{([a-z_]+)\}", path)
            ]
            operation = {
                "summary": f"PublishHub {path.removeprefix('/api/publishhub/')}",
                "operationId": re.sub(r"[^a-z0-9]+", "_", f"{method}_{path.removeprefix('/api/')}").rstrip("_"),
                "parameters": parameters,
                "responses": {"200": {"description": "PublishHub response"}},
            }
            if method == "post" and path in PROXY_BODIES:
                operation["requestBody"] = {"required": True, "content": PROXY_BODIES[path]}
        paths.setdefault(path, {})[method] = {**operation, "x-infohub-scopes": row["scopes"]}
    # Include only schemas reachable from the scoped operations.
    schemas = source.get("components", {}).get("schemas", {})
    needed: dict = {}

    def visit(node):
        if isinstance(node, dict):
            ref = node.get("$ref", "")
            if ref.startswith("#/components/schemas/"):
                name = ref.rsplit("/", 1)[-1]
                if name not in needed:
                    needed[name] = schemas[name]
                    visit(schemas[name])
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(paths)
    return {
        "openapi": source["openapi"], "info": {"title": "InfoHub integration API", "version": "1"},
        "paths": paths, "security": [{"bearerToken": []}],
        "components": {"schemas": needed, "securitySchemes": {"bearerToken": {"type": "http", "scheme": "bearer"}}},
    }
