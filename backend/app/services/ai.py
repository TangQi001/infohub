"""AI summaries.

Any OpenAI-compatible endpoint works, so this runs against OpenAI, DeepSeek, a
self-hosted gateway or a local model without code changes. Disabled by default:
with no key configured the reader simply never shows a summary.

Like translation this is on demand, not part of collection.
"""
from __future__ import annotations

import logging

import httpx

from ..config import settings

logger = logging.getLogger(__name__)

MAX_INPUT_CHARS = 12000

SYSTEM_PROMPT = (
    "你在为一个个人 RSS 阅读器写摘要。"
    "用 2-4 条短句列出读者在决定是否点开这篇文章前最想知道的信息。"
    "不要开场白，不要总结句，直接给要点。"
    "无论原文是什么语言，一律用简体中文回答。"
)


class SummaryUnavailable(RuntimeError):
    pass


def summarise(title: str, body: str, conf: dict | None = None) -> str:
    """Summarise an article. `conf` is the runtime settings dict; env is the fallback."""
    conf = conf or {}
    enabled = conf.get("ai_enabled", settings.ai_enabled)
    api_key = conf.get("ai_api_key") or settings.ai_api_key
    base_url = conf.get("ai_base_url") or settings.ai_base_url
    model = conf.get("ai_model") or settings.ai_model

    if not enabled or not api_key:
        raise SummaryUnavailable("AI summaries are off, or no API key is set (Settings -> AI)")

    content = f"Title: {title}\n\n{(body or '').strip()[:MAX_INPUT_CHARS]}"
    if not content.strip():
        raise SummaryUnavailable("nothing to summarise")

    try:
        with httpx.Client(timeout=60.0, proxy=settings.proxy_or_none) as client:
            resp = client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": content},
                    ],
                    "temperature": 0.2,
                },
            )
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as exc:
        raise SummaryUnavailable(f"AI request failed: {exc}") from exc

    try:
        return data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, AttributeError) as exc:
        raise SummaryUnavailable(f"unexpected AI response shape: {data}") from exc
