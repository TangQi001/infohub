"""InfoHub 作为 MCP 服务器（2026-12-03）：`POST /api/mcp`，Streamable HTTP 传输、只回 JSON（不开 SSE 流）。

客户端配置：地址填 https://<你的域名>/api/mcp，请求头 `Authorization: Bearer ih_api_…`
（设置 → 接口与 MCP 里发令牌）。工具清单和网页里的 AI 助手是同一份（services/hub_tools.py），
按令牌权限过滤；每次调用都带着这把令牌回调接口，权限由接口自己再查一遍。

不引 `mcp` 这个包：协议本身就是几种 JSON-RPC 消息，自己写几十行，镜像不用重装依赖。
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from ..services import hub_tools

router = APIRouter(tags=["mcp"])
log = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "infohub", "title": "InfoHub", "version": "1.0.0"}
INSTRUCTIONS = (
    "InfoHub 是一个信息聚合工具：RSS/社交媒体订阅、分组、文章阅读与 AI 处理、日报、视频生成与发布。"
    "常用动作有专门的工具（search_feed_catalog 找订阅源、subscribe_from_catalog 订阅、move_feeds 分组……）；"
    "其余功能先 list_api_endpoints 找接口再 call_api 调用。删除、发布等不可撤销的操作先征得用户同意。"
)


def _error(id_, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _result(id_, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _caller(request: Request) -> hub_tools.Caller:
    return hub_tools.Caller(authorization=request.headers.get("authorization"), cookie=request.headers.get("cookie"))


def _tool_list(request: Request) -> list[dict]:
    scopes = getattr(request.state, "integration_scopes", None)
    out = []
    for t in hub_tools.visible(scopes, hub_tools.level_of(getattr(request.state, "principal", None))):
        out.append({
            "name": t.name, "title": t.title, "description": t.description, "inputSchema": t.schema(),
            "annotations": {"title": t.title, "readOnlyHint": t.read_only, "destructiveHint": t.destructive,
                            "openWorldHint": False},
        })
    return out


async def _handle(request: Request, msg: dict) -> dict | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    method, id_, params = msg["method"], msg.get("id"), msg.get("params") or {}
    if id_ is None:  # 通知（notifications/initialized、cancelled……）：不回
        return None
    if method == "initialize":
        asked = str(params.get("protocolVersion") or "")
        return _result(id_, {
            "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _result(id_, {})
    if method == "tools/list":
        return _result(id_, {"tools": _tool_list(request)})
    if method == "tools/call":
        name = str(params.get("name") or "")
        scopes = getattr(request.state, "integration_scopes", None)
        level = hub_tools.level_of(getattr(request.state, "principal", None))
        if name not in {t.name for t in hub_tools.visible(scopes, level)}:
            return _error(id_, -32602, f"Unknown tool: {name}")
        caller = _caller(request)
        out = await run_in_threadpool(hub_tools.run, caller, name, params.get("arguments") or {})
        is_error = isinstance(out, dict) and "error" in out
        text = json.dumps(out, ensure_ascii=False, default=str)
        result = {"content": [{"type": "text", "text": text}], "isError": is_error}
        if not is_error and isinstance(out, dict):
            result["structuredContent"] = out
        return _result(id_, result)
    if method in {"resources/list", "prompts/list"}:
        return _result(id_, {method.split("/")[0]: []})
    return _error(id_, -32601, f"Method not found: {method}")


@router.post("/mcp", summary="MCP 服务（Streamable HTTP，JSON 响应）")
async def mcp(request: Request) -> Response:
    try:
        body = json.loads(await request.body() or b"null")
    except ValueError:
        return JSONResponse(_error(None, -32700, "Parse error"), status_code=400)
    if isinstance(body, list):
        replies = [r for r in [await _handle(request, m) for m in body] if r is not None]
        return JSONResponse(replies) if replies else Response(status_code=202)
    reply = await _handle(request, body)
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(reply)


@router.get("/mcp", include_in_schema=False)
def mcp_stream() -> Response:
    # 不提供服务器主动推送的 SSE 流；规范允许回 405。
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp", include_in_schema=False)
def mcp_end() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
