"""AI summaries.

Any OpenAI-compatible endpoint works, so this runs against OpenAI, DeepSeek, a
self-hosted gateway or a local model without code changes. Disabled by default:
with no key configured the reader simply never shows a summary.

Like translation this is on demand, not part of collection.
"""
from __future__ import annotations

import logging

from ..config import settings
from .llm import LLMUnavailable, chat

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


def summarise(title: str, body: str, conf: dict | None = None, owner_id: int | None = None) -> str:
    """Summarise an article. `conf` is the runtime settings dict; env is the fallback."""
    conf = conf or {}
    enabled = conf.get("ai_enabled", settings.ai_enabled)
    if not enabled:
        raise SummaryUnavailable("AI 摘要已关闭（设置 → AI）")

    content = f"Title: {title}\n\n{(body or '').strip()[:MAX_INPUT_CHARS]}"
    if not content.strip():
        raise SummaryUnavailable("nothing to summarise")

    try:
        return chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            conf,
            purpose="summary",
            owner_id=owner_id,
            temperature=0.2,
            timeout=60.0,
        )
    except LLMUnavailable as exc:
        raise SummaryUnavailable(str(exc)) from exc
