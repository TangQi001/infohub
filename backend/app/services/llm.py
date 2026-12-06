"""The one place that talks to a chat model -- now a thin layer over the M4 agent
registry (services/agents/registry.py, PydanticAI).

Summaries, pain-point scoring, AI picking, article writing and account routing all
want the same thing: a model named in runtime settings, a string back. The model is
always written `<provider>/<model>`, where the provider is a row in 「AI 供应商」
(ai_providers); keys and endpoints live there, not in these settings. Every call is
recorded in ai_usage with its purpose, so cost can be read per feature and per user.

2026-10-10: the separate ai_base_url / ai_api_key settings are gone (migrated once
into a provider by migrate_legacy_settings); pi is no longer used anywhere in InfoHub.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from pydantic_ai import Agent
from sqlalchemy.orm import Session

from ..db import session_scope
from .agents import registry

logger = logging.getLogger(__name__)


class LLMUnavailable(RuntimeError):
    """No usable model configured, or the model call failed."""


def spec_for(conf: dict | None, model_key: str = "ai_model") -> str:
    """The `<provider>/<model>` to use: the purpose-specific setting, else the default model."""
    conf = conf or {}
    return str(conf.get(model_key) or "").strip() or str(conf.get("ai_model") or "").strip()


def available(conf: dict | None, model_key: str = "ai_model", db: Session | None = None) -> bool:
    """Is there a model for this purpose whose provider exists, is enabled and has a key?"""
    spec = spec_for(conf, model_key)
    try:
        s = registry.parse_spec(spec)
    except registry.ModelUnavailable:
        return False

    def check(sess: Session) -> bool:
        p = registry.provider_by_name(sess, s.provider)
        return bool(p and p.enabled and (p.api_key or p.api_style == registry.EXTERNAL))

    if db is not None:
        return check(db)
    with session_scope() as sess:
        return check(sess)


def chat(
    messages: list[dict[str, str]],
    conf: dict | None = None,
    *,
    model_key: str = "ai_model",
    purpose: str = "chat",
    owner_id: int | None = None,
    temperature: float = 0.2,
    timeout: float = 90.0,
    max_tokens: int | None = None,
) -> str:
    """System messages become the agent's instructions, the rest the prompt. Returns the text."""
    spec = spec_for(conf, model_key)
    if not spec and owner_id:
        # 站点没配模型，但这个用户用自己的外部 Agent，也能跑（run_agent 先看个人选择）。
        with session_scope() as db:
            from . import ai_jobs
            if ai_jobs.own_agent_kind(db, owner_id):
                spec = f"{registry.OWN_AGENT}/any"
    if not spec:
        raise LLMUnavailable("没有配置模型（设置 → 出片引擎与模型 → 日报与 AI）")
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
    prompt = "\n\n".join(m["content"] for m in messages if m.get("role") != "system")
    agent = Agent(instructions=system or None)
    settings: dict[str, Any] = {"temperature": temperature}
    if max_tokens:
        settings["max_tokens"] = max_tokens
    # 思考强度（2026-10-21）：deepseek-v4.1-flash 一类思考型模型默认 high，写日报/长稿要 max。
    # 供应商不认这个字段会直接 400，所以只在设置里明确写了才传。
    effort_key = {"translate_model": "translate_reasoning_effort", "pain_model": "pain_reasoning_effort",
                  "ai_page_model": "ai_page_reasoning_effort"}.get(model_key)
    effort = str((conf or {}).get(effort_key) or (conf or {}).get("ai_reasoning_effort") or "").strip()
    if effort:
        settings["openai_reasoning_effort"] = effort
    try:
        with session_scope() as db:
            result = registry.run_agent(
                db, agent, prompt, spec=spec, purpose=purpose, owner_id=owner_id,
                timeout=timeout, model_settings=settings,
            )
    except registry.ModelUnavailable as exc:
        raise LLMUnavailable(str(exc)) from exc
    return str(result.output or "").strip()


_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.I)


def parse_json(raw: str) -> Any:
    """Parse a model's JSON answer, tolerating the wrappers models add.

    Even told not to, models fence their JSON and prepend a sentence. Stripping
    fences handles most of it; falling back to the outermost {...} or [...] span
    handles the rest. Anything past that is a real failure and says so.
    """
    text = _FENCE.sub("", raw.strip())
    # strict=False: models often put literal newlines/tabs inside long string values
    # (e.g. an HTML field); strict JSON rejects those as "Invalid control character".
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError:
        pass

    # Try the span that starts first, so an object containing arrays isn't mistaken for a bare array.
    spans = sorted(
        (text.find(o), o, c) for o, c in (("[", "]"), ("{", "}")) if text.find(o) >= 0
    )
    for start, _opener, closer in spans:
        end = text.rfind(closer)
        if start < end:
            try:
                return json.loads(text[start : end + 1], strict=False)
            except json.JSONDecodeError:
                continue
    raise LLMUnavailable(f"模型没有返回可解析的 JSON：{raw[:300]}")
