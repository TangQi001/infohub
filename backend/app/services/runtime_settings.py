"""Runtime settings: database values layered over the environment.

`config.Settings` stays the source of defaults (and the only thing that exists
before the database does). Anything listed in EDITABLE can be overridden at
runtime from the settings page, which writes to the `app_settings` table.

Reads are cached because collectors ask for these on every item; any write
clears the cache. The cache is per-process, so the api and worker containers
converge within CACHE_TTL of each other rather than instantly -- fine for
settings, and it avoids a database round trip per translated paragraph.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings as env
from ..models import AppSetting

logger = logging.getLogger(__name__)

CACHE_TTL = 15.0

Kind = Literal["str", "int", "bool", "secret", "choice"]


@dataclass(frozen=True, slots=True)
class Field:
    key: str
    kind: Kind
    default: Any
    group: str
    label: str
    choices: tuple[str, ...] = ()
    help: str = ""


EDITABLE: tuple[Field, ...] = (
    # -- translation --------------------------------------------------------
    Field("translate_provider", "choice", env.translate_provider, "translation",
          "翻译服务", ("google", "libre", "none"),
          "google 免费且无需密钥；libre 连接你自建的 LibreTranslate；none 关闭翻译。"),
    Field("translate_target_lang", "str", env.translate_target_lang, "translation",
          "默认翻译语言", (), "BCP-47 语言代码，例如 zh-CN、ja、en。"),
    Field("translate_url", "str", env.translate_url, "translation",
          "LibreTranslate 地址", (), "仅在翻译服务选 libre 时使用。"),
    Field("auto_translate_enabled", "bool", True, "translation",
          "自动翻译新内容", (),
          "抓到内容后自动翻译成中英双版本，不用等你点。已是目标语言的会跳过。"),
    Field("auto_translate_batch", "int", 40, "translation",
          "每轮翻译条数", (), "每 2 分钟一轮。调大补历史积压更快，但更容易被接口限流。"),
    Field("auto_translate_max_chars", "int", 4000, "translation",
          "正文翻译长度上限", (), "超长文章只翻前这么多字符，避免单篇消耗过大。"),

    # -- ai -----------------------------------------------------------------
    Field("ai_enabled", "bool", env.ai_enabled, "ai", "启用 AI 摘要"),
    Field("ai_base_url", "str", env.ai_base_url, "ai", "API 地址", (),
          "任何兼容 OpenAI 协议的接口都可以。"),
    Field("ai_api_key", "secret", env.ai_api_key, "ai", "API 密钥"),
    Field("ai_model", "str", env.ai_model, "ai", "模型"),

    # -- collection ---------------------------------------------------------
    Field("rss_interval_minutes", "int", env.rss_interval_minutes, "collection",
          "RSS 抓取间隔（分钟）"),
    Field("hackernews_interval_minutes", "int", env.hackernews_interval_minutes, "collection",
          "Hacker News 抓取间隔（分钟）"),
    Field("github_interval_minutes", "int", env.github_interval_minutes, "collection",
          "GitHub Trending 抓取间隔（分钟）"),
    Field("telegram_interval_minutes", "int", env.telegram_interval_minutes, "collection",
          "Telegram 抓取间隔（分钟）"),
    Field("twitter_interval_minutes", "int", 30, "collection",
          "X (Twitter) 抓取间隔（分钟）"),
    Field("twitter_bridge", "str", "", "collection",
          "X (Twitter) 桥接地址", (),
          "X 没有免费 RSS，需自备桥接。填含 {handle} 占位符的地址，"
          "例如自建 RSSHub 的 https://your-rsshub/twitter/user/{handle}。留空则 X 源不抓取。"),
    Field("retention_days", "int", env.retention_days, "collection",
          "内容保留天数", (), "填 0 表示永久保留。加星的内容永远不会被清理。"),
)

BY_KEY = {f.key: f for f in EDITABLE}

_cache: dict[str, Any] = {}
_cache_at = 0.0


def _coerce(field: Field, raw: str) -> Any:
    if field.kind == "int":
        try:
            return int(raw)
        except ValueError:
            return field.default
    if field.kind == "bool":
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    return raw


def load(db: Session, *, fresh: bool = False) -> dict[str, Any]:
    """Effective settings: env defaults with database overrides applied."""
    global _cache, _cache_at
    if not fresh and _cache and (time.monotonic() - _cache_at) < CACHE_TTL:
        return _cache

    values: dict[str, Any] = {f.key: f.default for f in EDITABLE}
    try:
        for row in db.execute(select(AppSetting)).scalars():
            field = BY_KEY.get(row.key)
            if field is not None:
                values[field.key] = _coerce(field, row.value)
    except Exception:
        # A missing table on first boot must not take the API down.
        logger.warning("could not read app_settings; using environment defaults", exc_info=True)

    _cache, _cache_at = values, time.monotonic()
    return values


def save(db: Session, updates: dict[str, Any]) -> dict[str, Any]:
    global _cache_at
    for key, value in updates.items():
        field = BY_KEY.get(key)
        if field is None:
            continue
        # An empty secret means "leave it alone", so a UI that never echoes the
        # current key back cannot wipe it by round-tripping the form.
        if field.kind == "secret" and not str(value).strip():
            continue
        text = str(value).lower() if field.kind == "bool" else str(value)
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=text))
        else:
            row.value = text
    db.flush()
    _cache_at = 0.0
    return load(db, fresh=True)


def describe(db: Session) -> list[dict[str, Any]]:
    """Field metadata plus current values, for rendering the settings page."""
    current = load(db, fresh=True)
    out = []
    for f in EDITABLE:
        value = current[f.key]
        out.append(
            {
                "key": f.key,
                "kind": f.kind,
                "group": f.group,
                "label": f.label,
                "choices": list(f.choices),
                "help": f.help,
                # Never send a stored secret back to the browser; just say whether one is set.
                "value": "" if f.kind == "secret" else value,
                "is_set": bool(value) if f.kind == "secret" else None,
            }
        )
    return out
