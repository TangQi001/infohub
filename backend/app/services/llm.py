"""The one place that talks to a chat model.

Summaries, pain-point scoring and the report fallback all want the same thing:
an OpenAI-compatible endpoint, the key and model from runtime settings, and a
string back. They used to want it in three slightly different ways, which is how
a project ends up with three different timeouts and two different ideas of what
an error looks like.

Endpoint choice stays the user's: any OpenAI-compatible base URL works, so this
runs against the ymo gateway, DeepSeek, OpenAI or something local unchanged.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from ..config import settings

logger = logging.getLogger(__name__)


class LLMUnavailable(RuntimeError):
    """No usable endpoint, or the endpoint refused."""


def resolve(conf: dict | None, *, model_key: str = "ai_model") -> tuple[str, str, str]:
    """(base_url, api_key, model) from runtime settings, falling back to env.

    `model_key` lets a caller prefer a purpose-specific model -- pain scoring on
    a cheap one, the daily report on a stronger one -- while sharing the single
    endpoint and key. A blank override means "use the default model".
    """
    conf = conf or {}
    base_url = str(conf.get("ai_base_url") or settings.ai_base_url)
    api_key = str(conf.get("ai_api_key") or settings.ai_api_key)
    model = str(conf.get(model_key) or "").strip() or str(conf.get("ai_model") or settings.ai_model)
    return base_url.rstrip("/"), api_key, model


def chat(
    messages: list[dict[str, str]],
    conf: dict | None = None,
    *,
    model_key: str = "ai_model",
    temperature: float = 0.2,
    timeout: float = 90.0,
    max_tokens: int | None = None,
) -> str:
    base_url, api_key, model = resolve(conf, model_key=model_key)
    if not api_key:
        raise LLMUnavailable("没有配置 API 密钥（设置 → AI）")

    body: dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature}
    if max_tokens:
        body["max_tokens"] = max_tokens

    try:
        with httpx.Client(timeout=timeout, proxy=settings.proxy_or_none) as client:
            resp = client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=body,
            )
    except httpx.HTTPError as exc:
        raise LLMUnavailable(f"请求失败：{exc}") from exc

    if resp.status_code >= 400:
        # Gateways say useful things in the body and nothing in the status line.
        # Measured: 403 INSUFFICIENT_BALANCE (out of credit) and 404
        # model_not_found (the gateway quietly dropped that model from its
        # lineup) are both one-line fixes if you can see the body, and complete
        # mysteries if all you log is the status code.
        detail = resp.text[:400].replace("\n", " ")
        raise LLMUnavailable(f"HTTP {resp.status_code}：{detail}")

    try:
        data = resp.json()
        return (data["choices"][0]["message"]["content"] or "").strip()
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMUnavailable(f"响应结构不认识：{resp.text[:300]}") from exc


_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.I)


def parse_json(raw: str) -> Any:
    """Parse a model's JSON answer, tolerating the wrappers models add.

    Even told not to, models fence their JSON and prepend a sentence. Stripping
    fences handles most of it; falling back to the outermost {...} or [...] span
    handles the rest. Anything past that is a real failure and says so.
    """
    text = _FENCE.sub("", raw.strip())
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    for opener, closer in (("[", "]"), ("{", "}")):
        start, end = text.find(opener), text.rfind(closer)
        if 0 <= start < end:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise LLMUnavailable(f"模型没有返回可解析的 JSON：{raw[:300]}")
