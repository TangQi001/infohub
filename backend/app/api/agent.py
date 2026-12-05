"""InfoHub 的 AI 助手（2026-12-03）：网页右侧那一栏。

框架用 PydanticAI（已经是 InfoHub 的模型层，services/agents/registry.py），工具是 services/hub_tools.py
里和 MCP 共用的那一份：找订阅源、订阅、建分组、批量分组、读文章、调任意接口……每个工具都带着
当前登录用户的 cookie 回调接口，所以助手能做的事 = 这个人在网页上能做的事。

返回 NDJSON 流，一行一个事件，网页边收边显示「正在搜索订阅源…」：
  {"type":"start","model":…}
  {"type":"tool_call","id":…,"name":…,"title":…,"args":{…}}
  {"type":"tool_result","id":…,"name":…,"ok":true,"preview":"…"}
  {"type":"note","content":…}        模型在调工具之间说的话
  {"type":"text","content":…}        最后的回答
  {"type":"done","mutated":true}     mutated=这一轮改过数据，网页刷新侧栏
  {"type":"error","message":…}

模型不流式（逐字），只按步骤推：中转网关的流式 + 工具调用没验证过，非流式是实测可用的（2026-12-03 nai-chat）。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from pydantic_ai import Agent, Tool
from pydantic_ai.messages import (
    ModelRequest, ModelResponse, RetryPromptPart, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart,
)
from pydantic_ai.usage import UsageLimits
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..services import hub_tools, llm, runtime_settings
from ..services.agents import registry
from .auth import principal_of

router = APIRouter(prefix="/agent", tags=["agent"])
log = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Shanghai")

PAGES = {
    "rss": "用户正在「RSS 订阅」页面：管理 RSS 订阅源和分组。",
    "sources": "用户正在「全部渠道与分组」页面。",
    "social": "用户正在「社交媒体」页面：X、抖音、小红书等账号和关键词。",
    "reader": "用户正在阅读文章列表。",
}

INSTRUCTIONS = """你是 InfoHub 里的 AI 助手。InfoHub 是用户自己的信息聚合工具：订阅 RSS 和社交媒体、按分组阅读、
AI 摘要翻译、生成日报、做视频和发布。你通过工具直接操作 InfoHub，不要让用户自己去点。

做事方式：
- 找订阅源：用 search_feed_catalog 多换几个关键词搜（中英文都试，必要时按 tag 筛），挑质量高、更新活跃、
  和用户需求最贴的；目录里没有的网站用 discover_feed 从网址找 RSS。已订阅（subscribed=true）的不要重复加。
- 添加订阅：用 subscribe_from_catalog（目录里的）或 add_feed（自己找到的地址），并放进合适的分组。
  用户没指定分组时，先 list_folders 看现有分组，能归进去就归进去，确实没有合适的才新建（名字简短，2～6 个字）。
- 自动分组：list_feeds 拿到渠道，按主题归类，用 move_feeds 一组一组地移，尽量沿用已有分组。
- 用户只是让你「推荐」「看看有什么」时，列出候选让用户挑；明确说「加上」「帮我订阅」「整理一下」时直接做。
- 添加、移动、改名都可以撤销，直接做；删除、发布这类不可撤销的操作，必须先列出来等用户明确同意。
- 专门的工具没覆盖的功能：先 list_api_endpoints 找接口，再 call_api 调用。
- 一次最多加 15 个订阅，别一口气塞太多；做完用简短的中文汇报：加了什么、放进了哪个分组、哪些失败了以及原因。
- 回答用简体中文，简洁，可以用 Markdown 列表。不要编造工具没返回的结果。"""


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20_000)


class ChatIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)
    page: str | None = Field(default=None, max_length=40)


def _history(messages: list[ChatMessage]) -> list:
    out: list = []
    for m in messages[:-1]:
        if m.role == "user":
            out.append(ModelRequest(parts=[UserPromptPart(content=m.content)]))
        elif m.content.strip():
            out.append(ModelResponse(parts=[TextPart(content=m.content)]))
    return out


def _preview(value, limit: int = 240) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _tools(caller: hub_tools.Caller) -> list[Tool]:
    out = []
    for t in hub_tools.TOOLS:
        def fn(_name=t.name, **kwargs):
            return hub_tools.run(caller, _name, kwargs)
        out.append(Tool.from_schema(fn, name=t.name, description=t.description, json_schema=t.schema(),
                                    sequential=not t.read_only))
    return out


@router.get("/status", summary="AI 助手用哪个模型、能不能用")
def status(db: Session = Depends(get_db)) -> dict:
    conf = runtime_settings.load(db)
    spec = llm.spec_for(conf, "agent_model")
    return {"model": spec, "available": llm.available(conf, "agent_model", db=db),
            "tools": [t.describe() for t in hub_tools.TOOLS]}


@router.post("/chat", summary="和 AI 助手对话（NDJSON 流）")
def chat(body: ChatIn, request: Request, db: Session = Depends(get_db)) -> StreamingResponse:
    principal = principal_of(request)
    if getattr(request.state, "integration_scopes", None) is not None:
        raise HTTPException(403, "AI 助手只在网页里用；外部 Agent 请直接接 MCP（/api/mcp）")
    if body.messages[-1].role != "user":
        raise HTTPException(422, "最后一条要是用户的话")
    conf = runtime_settings.load(db)
    spec = llm.spec_for(conf, "agent_model")
    if not spec:
        raise HTTPException(503, "还没选 AI 助手的模型：设置 → 接口与 MCP → AI 助手")
    try:
        s = registry.parse_spec(spec)
    except registry.ModelUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    prov = registry.provider_by_name(db, s.provider)
    if prov is None or not prov.enabled or not prov.api_key:
        raise HTTPException(503, f"AI 助手的模型 {spec} 不可用：供应商不存在、已停用或没填 key（设置 → AI 供应商）")
    db.expunge(prov)
    try:
        pricing = json.loads(prov.pricing or "{}").get(s.model)
    except (ValueError, AttributeError):
        pricing = None
    effort = str(conf.get("agent_reasoning_effort") or "").strip()
    model_settings = {"temperature": 0.3, **({"openai_reasoning_effort": effort} if effort else {})}

    caller = hub_tools.Caller(cookie=request.headers.get("cookie"), authorization=request.headers.get("authorization"))
    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    page = PAGES.get(body.page or "", "")
    agent = Agent(
        instructions=f"{INSTRUCTIONS}\n\n现在是 {now}（北京时间）。用户：{principal.username}。{page}",
        tools=_tools(caller),
    )
    prompt = body.messages[-1].content
    history = _history(body.messages)
    proxy = settings.proxy_or_none if prov.use_proxy else None

    async def events():
        counted = registry._RawUsage()
        started = time.monotonic()
        titles = {t.name: t.title for t in hub_tools.TOOLS}

        def line(obj: dict) -> bytes:
            return (json.dumps(obj, ensure_ascii=False, default=str) + "\n").encode()

        yield line({"type": "start", "model": spec})
        ok, error = True, ""
        try:
            async with httpx.AsyncClient(proxy=proxy, timeout=httpx.Timeout(180.0, connect=30.0),
                                         event_hooks={"response": [counted.hook]}) as client:
                model = registry._build(prov, s.model, client)
                async with agent.iter(prompt, message_history=history, model=model, model_settings=model_settings,
                                      usage_limits=UsageLimits(request_limit=30)) as run:
                    async for node in run:
                        if Agent.is_call_tools_node(node):
                            parts = node.model_response.parts
                            calls = [p for p in parts if isinstance(p, ToolCallPart)]
                            if calls:
                                for p in parts:
                                    if isinstance(p, TextPart) and p.content.strip():
                                        yield line({"type": "note", "content": p.content.strip()})
                                for p in calls:
                                    yield line({"type": "tool_call", "id": p.tool_call_id, "name": p.tool_name,
                                                "title": titles.get(p.tool_name, p.tool_name), "args": p.args_as_dict()})
                        elif Agent.is_model_request_node(node):
                            for p in node.request.parts:
                                if isinstance(p, ToolReturnPart):
                                    bad = isinstance(p.content, dict) and "error" in p.content
                                    yield line({"type": "tool_result", "id": p.tool_call_id, "name": p.tool_name,
                                                "ok": not bad, "preview": _preview(p.content.get("error") if bad else p.content)})
                                elif isinstance(p, RetryPromptPart) and p.tool_name:
                                    yield line({"type": "tool_result", "id": p.tool_call_id, "name": p.tool_name,
                                                "ok": False, "preview": _preview(p.model_response())})
                    result = run.result
                yield line({"type": "text", "content": str(result.output if result else "")})
        except Exception as exc:  # noqa: BLE001 - 一切失败都要回到网页上
            ok = False
            error = f"{type(exc).__name__}: {str(exc).replace(prov.api_key, '[redacted]')}"
            log.warning("agent chat failed: %s", error[:500])
            yield line({"type": "error", "message": error[:800]})
        finally:
            registry.record_usage(purpose="agent", model=spec, owner_id=principal.user_id, usage=counted, ok=ok,
                                  seconds=time.monotonic() - started, error=error, pricing=pricing)
        yield line({"type": "done", "mutated": caller.mutated})

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
