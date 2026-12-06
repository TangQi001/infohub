"""InfoHub 的 AI 助手（2026-12-03；2026-12-06 升级为全局上下文感知 Agent）：网页右侧那一栏。

框架用 PydanticAI（已经是 InfoHub 的模型层，services/agents/registry.py），工具是 services/hub_tools.py
里和 MCP 共用的那一份：找订阅源、订阅、建分组、批量分组、记笔记、生成分组日报、读文章、做视频、发布、调任意接口……
每个工具都带着当前登录用户的 cookie 回调接口，所以助手能做的事 = 这个人在网页上能做的事。

同时默认感知用户当前所在的分组、渠道、正在阅读的文章或日报以及选中的引文片段。

返回 NDJSON 流，一行一个事件，网页边收边显示「正在搜索订阅源…」：
  {"type":"start","model":…}
  {"type":"tool_call","id":…,"name":…,"title":…,"args":{…}}
  {"type":"tool_result","id":…,"name":…,"ok":true,"preview":"…"}
  {"type":"note","content":…}        模型在调工具之间说的话
  {"type":"text","content":…}        最后的回答
  {"type":"done","mutated":true}     mutated=这一轮改过数据，网页刷新侧栏/列表/笔记
  {"type":"error","message":…}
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
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Entry, EntryNote, Feed, FeedSubscription, Folder, FolderDigest
from ..services import hub_tools, llm, runtime_settings, tenancy
from ..services.agents import registry
from ..services.webpages import effective_content
from .auth import principal_of

router = APIRouter(prefix="/agent", tags=["agent"])
log = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Shanghai")

PAGES = {
    "rss": "用户正在「RSS 订阅」设置页面：管理 RSS 订阅源和分组。",
    "sources": "用户正在「全部渠道与分组」设置页面。",
    "social": "用户正在「社交媒体」设置页面：X、抖音、小红书等账号和关键词。",
    "reader": "用户正在阅读器主界面。",
    "starred": "用户正在「收藏」页面。",
    "starred_notes": "用户正在「收藏 → 我的笔记」视图查看划线高亮和批注。",
    "home": "用户正在「首页」信息总览。",
    "report": "用户正在「每日日报」页面。",
    "createhub": "用户正在 CreateHub 内容制作工作区。",
    "publishhub": "用户正在 PublishHub 发布与运营工作区。",
}

INSTRUCTIONS = """你是 InfoHub 里的全能 AI Agent 助手。InfoHub 是用户自己的信息聚合与创作平台：
订阅 RSS/社交媒体/网站、按分组阅读、划线记笔记、AI 摘要翻译、文件夹每日日报、视频制作（CreateHub）以及多平台图文/视频发布。
你通过工具直接操作 InfoHub 的各个接口，不要让用户自己去点。

上下文感知：
- 系统提示末尾会告诉你用户当前打开的分组、订阅源、文章（含正文摘录和已有笔记）或分组日报。
- 当用户说「这篇」「这个分组」「记条笔记」「做成视频」「开启每日日报」「总结一下」时，默认指代当前打开的上下文，直接用对应的 id 调用工具，无需再反问用户要 id。

做事方式：
- 问答与阅读：直接基于当前文章/分组内容回答；需要更多文章或全文时调 list_entries / get_entry / list_notes。
- 笔记与高亮：用 create_note 给文章添加高亮和批注，用 list_notes / update_note 管理笔记。
- 文件夹每日日报：用 configure_folder_digest 开启或关闭分组每日日报，用 generate_folder_digest 立即生成，用 list_folder_digests 查看历史日报。
- 找订阅源与整理：用 search_feed_catalog 多换关键词搜（中英文都试），目录里没有的用 discover_feed；添加用 subscribe_from_catalog 或 add_feed；自动分组用 move_feeds。已订阅（subscribed=true）不要重复加。
- 视频制作与发布：用 create_video_from_entry / list_create_tasks / list_desk / approve_and_publish / publish_article 等工具操作。
- 专门工具未覆盖的功能：先用 list_api_endpoints 查接口目录，再用 call_api 直接调用 InfoHub 任意开放接口。
- 添加、移动、改名、记笔记、生成日报、排视频都可以直接做；删除、正式发布这类不可撤销的操作，必须先列出来等用户明确同意。
- 一次最多加 15 个订阅；做完用简短清晰的简体中文汇报结果，不要编造工具没返回的数据。"""


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20_000)


class AgentContext(BaseModel):
    workspace: str | None = Field(default=None, max_length=32)
    view: str | None = Field(default=None, max_length=40)
    folder_id: int | None = None
    folder_name: str | None = Field(default=None, max_length=120)
    feed_id: int | None = None
    feed_title: str | None = Field(default=None, max_length=300)
    entry_id: int | None = None
    entry_title: str | None = Field(default=None, max_length=600)
    digest_id: int | None = None
    digest_date: str | None = Field(default=None, max_length=20)
    selected_quote: str | None = Field(default=None, max_length=4000)


class ChatIn(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)
    page: str | None = Field(default=None, max_length=40)
    context: AgentContext | None = None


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


def _tools(caller: hub_tools.Caller, level: str) -> list[Tool]:
    out = []
    for t in hub_tools.visible(None, level):
        if t.extra.get("mcp_only"):
            continue
        def fn(_name=t.name, **kwargs):
            return hub_tools.run(caller, _name, kwargs)
        out.append(Tool.from_schema(fn, name=t.name, description=t.description, json_schema=t.schema(),
                                    sequential=not t.read_only))
    return out


def _build_context_block(db: Session, uid: int, ctx: AgentContext | None, page: str | None) -> str:
    lines: list[str] = []
    if page and page in PAGES:
        lines.append(PAGES[page])
    if ctx is None:
        return "\n".join(lines)

    if ctx.workspace:
        lines.append(f"当前工作区：{ctx.workspace}；当前视图：{ctx.view or page or 'reader'}")

    # 当前分组上下文
    folder_row: Folder | None = None
    if ctx.folder_id:
        f = db.get(Folder, ctx.folder_id)
        if f is not None and f.owner_id == uid:
            folder_row = f
    elif ctx.folder_name:
        folder_row = db.execute(
            select(Folder).where(Folder.owner_id == uid, Folder.name == ctx.folder_name)
        ).scalar_one_or_none()

    if folder_row is not None:
        feed_rows = db.execute(
            select(Feed.id, Feed.title, FeedSubscription.title)
            .join(FeedSubscription, tenancy.sub_join(uid))
            .where(FeedSubscription.folder == folder_row.name)
            .limit(25)
        ).all()
        feed_names = ", ".join(f"{(st or ft)}(id={fid})" for fid, ft, st in feed_rows)
        lines.append(
            f"当前打开的分组：「{folder_row.name}」(folder_id={folder_row.id}，"
            f"每日日报={'已开启' if folder_row.daily_digest_enabled else '未开启'}，"
            f"包含订阅源 {len(feed_rows)} 个{('：' + feed_names) if feed_names else ''})"
        )
        latest_digest = db.execute(
            select(FolderDigest)
            .where(FolderDigest.folder_id == folder_row.id, FolderDigest.user_id == uid, FolderDigest.status == "ready")
            .order_by(FolderDigest.digest_date.desc())
            .limit(1)
        ).scalar_one_or_none()
        if latest_digest:
            lines.append(
                f"该分组最新日报（{latest_digest.digest_date}，digest_id={latest_digest.id}）："
                f"{latest_digest.headline or ''} — {(latest_digest.summary or '')[:400]}"
            )
    elif ctx.folder_name:
        lines.append(f"当前打开的分组：「{ctx.folder_name}」")

    # 当前订阅源上下文
    if ctx.feed_id:
        sub = tenancy.get_sub(db, uid, ctx.feed_id)
        feed = db.get(Feed, ctx.feed_id) if sub is not None else None
        if feed is not None:
            title = (sub.title if sub and sub.title else feed.title)
            lines.append(f"当前打开的订阅源：「{title}」(feed_id={feed.id}，分组={sub.folder or '未分组'}，类型={feed.kind.value})")

    # 当前打开的分组日报详情
    if ctx.digest_id:
        d = db.get(FolderDigest, ctx.digest_id)
        if d is not None and d.user_id == uid:
            f = db.get(Folder, d.folder_id)
            lines.append(
                f"当前正在阅读分组日报（digest_id={d.id}，分组={f.name if f else ''}，日期={d.digest_date}，状态={d.status}）：\n"
                f"标题：{d.headline or ''}\n"
                f"概览：{d.summary or ''}\n"
                f"详细内容：{(d.payload or '')[:3000]}"
            )

    # 当前正在阅读的文章上下文（校验用户订阅权限）
    if ctx.entry_id:
        entry = db.get(Entry, ctx.entry_id)
        if entry is not None and tenancy.get_sub(db, uid, entry.feed_id) is not None:
            feed = db.get(Feed, entry.feed_id)
            sub = tenancy.get_sub(db, uid, entry.feed_id)
            feed_name = (sub.title if sub and sub.title else (feed.title if feed else ""))
            _, body = effective_content(entry)
            text_content = (entry.translation or body or "").strip()
            entry_notes = list(
                db.execute(
                    select(EntryNote)
                    .where(EntryNote.user_id == uid, EntryNote.entry_id == entry.id)
                    .order_by(EntryNote.created_at.asc())
                    .limit(15)
                ).scalars()
            )
            block = [
                f"当前正在阅读的文章（entry_id={entry.id}）：",
                f"- 标题：{entry.title_translated or entry.title}",
                *([] if not entry.title_translated or entry.title_translated == entry.title else [f"- 原标题：{entry.title}"]),
                f"- 来源：{feed_name}（feed_id={entry.feed_id}，分组={sub.folder if sub else '未分组'}）",
                *([] if not entry.url else [f"- 链接：{entry.url}"]),
                *([] if not entry.summary else [f"- 已有摘要：{entry.summary[:800]}"]),
            ]
            if entry_notes:
                notes_str = "; ".join(f"[{n.color}]「{n.quote[:120]}」" + (f" 批注：{n.note[:160]}" if n.note else "") for n in entry_notes)
                block.append(f"- 用户已记录的笔记（{len(entry_notes)} 条）：{notes_str}")
            if text_content:
                block.append(f"- 正文节选：\n{text_content[:4200]}")
            lines.append("\n".join(block))

    if ctx.selected_quote and ctx.selected_quote.strip():
        lines.append(f"用户在文章中刚刚选中的片段：\n「{ctx.selected_quote.strip()[:2000]}」")

    return "\n\n".join(lines)


@router.get("/status", summary="AI 助手用哪个模型、能不能用")
def status(request: Request, db: Session = Depends(get_db)) -> dict:
    principal = principal_of(request)
    level = hub_tools.level_of(principal)
    conf = runtime_settings.load(db)
    spec = llm.spec_for(conf, "agent_model")
    return {"model": spec, "available": llm.available(conf, "agent_model", db=db),
            "tools": [t.describe() for t in hub_tools.visible(None, level)]}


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

    uid = tenancy.uid_of(request, db)
    level = hub_tools.level_of(principal)
    ctx_block = _build_context_block(db, uid, body.context, body.page)

    caller = hub_tools.Caller(cookie=request.headers.get("cookie"), authorization=request.headers.get("authorization"))
    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    instructions = f"{INSTRUCTIONS}\n\n现在是 {now}（北京时间）。用户：{principal.username}（权限层：{level}）。"
    if ctx_block:
        instructions += f"\n\n=== 当前页面上下文 ===\n{ctx_block}"

    agent = Agent(
        instructions=instructions,
        tools=_tools(caller, level),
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
