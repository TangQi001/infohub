"""模型供应商登记、建模型、跑代理、记用量。

模型一律写成 `<供应商名>/<模型名>`（和设置里的 model_* 键、pi 的 provider/model 同一个格式）。
供应商名里可以有中文（「硅基流动」），模型名里可以有斜杠（「deepseek-ai/DeepSeek-V3.2」），
所以只按**第一个**斜杠切。

为什么每次调用新建 httpx 客户端：worker 在 APScheduler 的线程里跑，每次 asyncio.run 都是一个新事件循环，
跨循环复用 AsyncClient 会报错。新建的开销和一次几分钟的模型调用比可以忽略。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any
from types import SimpleNamespace

import httpx
from openai import AsyncOpenAI
from pydantic_ai import Agent
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.providers.openai import OpenAIProvider
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...db import session_scope
from ...models import AIProvider, AIUsage

logger = logging.getLogger(__name__)

API_STYLES = ("chat", "responses", "external")
# 外部 Agent（services/ai_jobs.py）：不填地址和 key，模型名是执行器类型 codex / claude / any。
EXTERNAL = "external"
# 这些用途不交给外部 Agent：试连要测的就是站点供应商本身。
NO_EXTERNAL = frozenset({"test"})
# 用户「我自己的 Agent」时 spec 里显示的名字（记用量用）。
OWN_AGENT = "我的Agent"
# pi 的 models.json 里 api 字段 → 我们的 api_style。别的取值（anthropic-messages 之类）不认，导入时跳过并说出来。
PI_API_STYLES = {"openai-completions": "chat", "openai-responses": "responses"}


class ModelUnavailable(RuntimeError):
    """模型配置不对（供应商不存在、停用、没 key），或者调用失败。"""


@dataclass(frozen=True)
class Spec:
    provider: str
    model: str

    def __str__(self) -> str:
        return f"{self.provider}/{self.model}"


def parse_spec(spec: str) -> Spec:
    provider, sep, model = (spec or "").strip().partition("/")
    if not sep or not provider.strip() or not model.strip():
        raise ModelUnavailable(f"模型要写成「供应商名/模型名」，收到 {spec!r}")
    return Spec(provider.strip(), model.strip())


def provider_by_name(db: Session, name: str) -> AIProvider | None:
    return db.execute(select(AIProvider).where(AIProvider.name == name)).scalar_one_or_none()


def _build(prov: AIProvider, model_name: str, client: httpx.AsyncClient, *, no_retries: bool = False):
    if no_retries:
        sdk = AsyncOpenAI(base_url=prov.base_url.rstrip("/"), api_key=prov.api_key, http_client=client, max_retries=0)
        provider = OpenAIProvider(openai_client=sdk)
    else:
        provider = OpenAIProvider(base_url=prov.base_url.rstrip("/"), api_key=prov.api_key, http_client=client)
    if prov.api_style == "responses":
        return OpenAIResponsesModel(model_name, provider=provider)
    return OpenAIChatModel(model_name, provider=provider)


def record_usage(
    *, purpose: str, model: str, owner_id: int | None, usage: Any = None,
    ok: bool = True, seconds: float = 0, error: str = "", pricing: dict | None = None,
) -> None:
    """记一行用量。用独立事务：调用失败、外面回滚了，这一行也要留下（失败也花钱）。"""
    try:
        with session_scope() as db:
            incoming = int(getattr(usage, 'input_tokens', 0) or 0)
            outgoing = int(getattr(usage, 'output_tokens', 0) or 0)
            cost = ((incoming * pricing['input'] + outgoing * pricing['output']) / 1_000_000) if pricing and (incoming or outgoing) else None
            db.add(AIUsage(
                cost_usd=cost,
                purpose=purpose[:40], model=model[:160], owner_id=owner_id,
                input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
                output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
                requests=int(getattr(usage, "requests", 0) or 0) or 1,
                ok=ok, seconds=int(seconds), error=error[:2000],
            ))
    except Exception:  # noqa: BLE001 - 记账失败不能让正事失败
        logger.exception("could not record ai usage for %s", purpose)


def run_agent(
    db: Session,
    agent: Agent,
    prompt: str,
    *,
    spec: str,
    purpose: str,
    owner_id: int | None = None,
    timeout: float = 900.0,
    model_settings: dict | None = None,
):
    """用 `spec` 指定的模型跑一次代理，记用量，返回 PydanticAI 的结果对象。

    不设 max_tokens：思考型模型会把额度吃光、返回空（2026-10-09 beatreel 横测踩过）。
    超时默认 900 秒，和原来 pi 写日报一样——忙的一天语料几百 KB，flash 模型要几分钟。
    """
    if purpose not in NO_EXTERNAL:
        from .. import ai_jobs
        own = ai_jobs.own_agent_kind(db, owner_id)
        if own:
            return _run_external(db, agent, prompt, label=f"{OWN_AGENT}/{own}", kind=own, assignee_id=owner_id,
                                 purpose=purpose, owner_id=owner_id, timeout=timeout)
    s = parse_spec(spec)
    prov = provider_by_name(db, s.provider)
    if prov is None:
        raise ModelUnavailable(f"「AI 供应商」里没有 {s.provider}（模型 {spec}）")
    if not prov.enabled:
        raise ModelUnavailable(f"供应商 {s.provider} 已停用")
    if getattr(prov, "api_style", "chat") == EXTERNAL:
        from .. import ai_jobs
        return _run_external(db, agent, prompt, label=str(s), kind=ai_jobs.norm_kind(s.model), assignee_id=None,
                             purpose=purpose, owner_id=owner_id, timeout=timeout)
    if not prov.api_key:
        raise ModelUnavailable(f"供应商 {s.provider} 没填 API key")
    proxy = settings.proxy_or_none if prov.use_proxy else None
    counted = _RawUsage()
    try:
        pricing = json.loads(prov.pricing or '{}').get(s.model)
    except (ValueError, AttributeError):
        pricing = None

    async def _go():
        async with httpx.AsyncClient(
            proxy=proxy, timeout=httpx.Timeout(timeout, connect=30.0),
            event_hooks={"response": [counted.hook]},
        ) as client:
            model = _build(prov, s.model, client, no_retries=purpose == 'ai_page')
            if purpose == 'ai_page':
                async def consume():
                    async with agent.run_stream(prompt, model=model, model_settings=model_settings) as stream:
                        output = await stream.get_output()
                        usage = stream.usage()
                    return SimpleNamespace(output=output, usage=lambda: usage)
                return await asyncio.wait_for(consume(), timeout=timeout)
            return await agent.run(prompt, model=model, model_settings=model_settings)

    started = time.monotonic()
    try:
        result = asyncio.run(_go())
    except Exception as exc:
        record_usage(purpose=purpose, model=str(s), owner_id=owner_id, usage=counted, ok=False,
                     seconds=time.monotonic() - started, pricing=pricing,
                     error=f"{type(exc).__name__}: {str(exc).replace(prov.api_key, '[redacted]')}")
        raise ModelUnavailable(f"{s} 调用失败：{type(exc).__name__}: {str(exc).replace(prov.api_key, '[redacted]')[:600]}") from exc
    lib = result.usage()
    # 优先用自己从响应里数的：中转网关的 usage 字段五花八门（2026-10-09 实测 nai-chat 同时带
    # OpenAI 和 Anthropic 两套字段），PydanticAI 1.60 读它时把 prompt_tokens / completion_tokens 丢成了 0。
    usage = counted if (counted.input_tokens or counted.output_tokens) else lib
    record_usage(purpose=purpose, model=str(s), owner_id=owner_id, usage=usage,
                 seconds=time.monotonic() - started, pricing=pricing)
    return result


def _run_external(db: Session, agent: Agent, prompt: str, *, label: str, kind: str, assignee_id: int | None,
                  purpose: str, owner_id: int | None, timeout: float):
    """交给外部 Agent（services/ai_jobs.py）。执行器不在线就马上报错，不傻等。"""
    from .. import ai_jobs
    if not ai_jobs.runners_online(db, assignee_id, kind):
        who = "你自己的" if assignee_id else "站点管理员的"
        raise ModelUnavailable(f"外部 Agent 不在线：{who} {kind} 执行器最近没有来领任务"
                               "（设置 → AI 供应商 → 外部 Agent 里看安装方法）")
    model = ai_jobs.external_model(owner_id=owner_id, assignee_id=assignee_id, purpose=purpose, kind=kind,
                                   timeout=max(timeout, ai_jobs.DEFAULT_TIMEOUT))
    started = time.monotonic()
    try:
        result = asyncio.run(agent.run(prompt, model=model))
    except Exception as exc:
        record_usage(purpose=purpose, model=label, owner_id=owner_id, ok=False,
                     seconds=time.monotonic() - started, error=f"{type(exc).__name__}: {exc}")
        raise ModelUnavailable(f"{label} 调用失败：{str(exc)[:600]}") from exc
    record_usage(purpose=purpose, model=label, owner_id=owner_id, usage=SimpleNamespace(requests=1),
                 seconds=time.monotonic() - started)
    return result


class _RawUsage:
    """从每个 HTTP 响应体里自己数 token（chat 接口的 prompt/completion_tokens，responses 接口的 input/output_tokens）。"""

    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.requests = 0

    async def hook(self, response: httpx.Response) -> None:
        if response.request.method != "POST" or response.status_code >= 400:
            return
        if 'text/event-stream' in response.headers.get('content-type', ''):
            return
        try:
            await response.aread()  # 读进缓存；SDK 之后再读拿的是同一份
            u = response.json().get("usage") or {}
        except Exception:  # noqa: BLE001 - 流式、非 JSON 都不算
            return
        self.requests += 1
        self.input_tokens += int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
        self.output_tokens += int(u.get("completion_tokens") or u.get("output_tokens") or 0)


# ------------------------------------------------------------------ 从 pi 导入
def import_pi_models(db: Session, data: dict) -> dict[str, list[str]]:
    """把 pi 的 ~/.pi/agent/models.json 导成供应商。已有的同名供应商更新地址、key、模型列表，不动它的开关。"""
    report: dict[str, list[str]] = {"created": [], "updated": [], "skipped": []}
    providers = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(providers, dict):
        raise ValueError("不是 pi 的 models.json：没有 providers")
    for name, p in providers.items():
        if not isinstance(p, dict):
            continue
        style = PI_API_STYLES.get(str(p.get("api") or ""))
        base_url = str(p.get("baseUrl") or "").strip()
        if not style or not base_url:
            report["skipped"].append(f"{name}（api={p.get('api')!r} 不认识或没有 baseUrl）")
            continue
        models = [str(m.get("id")) for m in p.get("models") or [] if isinstance(m, dict) and m.get("id")]
        row = provider_by_name(db, str(name))
        if row is None:
            db.add(AIProvider(name=str(name)[:60], base_url=base_url, api_key=str(p.get("apiKey") or ""),
                              api_style=style, models=json.dumps(models, ensure_ascii=False),
                              note="从 pi models.json 导入"))
            report["created"].append(str(name))
        else:
            row.base_url = base_url
            row.api_style = style
            row.models = json.dumps(models, ensure_ascii=False)
            if p.get("apiKey"):
                row.api_key = str(p.get("apiKey"))
            report["updated"].append(str(name))
    db.flush()
    return report
