"""Background translation, so entries are bilingual before you open them.

On-demand translation meant every article cost a visible wait. This walks the
backlog instead: newest first, a bounded batch per pass, with a pause between
calls. The originals are never touched -- `title_translated` and `translation`
sit alongside them and the reader shows both.

Two rules keep this from burning the free endpoint's quota:

* Entries already in the target language are skipped (a Chinese post does not
  need translating into Chinese), but still marked done so they are not
  reconsidered every pass.
* The first failure ends the pass. A failure here is almost always rate
  limiting, and the useful response to that is to stop, not to keep going.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Entry, Feed, FeedKind
from .translate import TranslationUnavailable, already_in_target, translate

logger = logging.getLogger(__name__)

# GitHub Trending titles are "#3 owner/repo" -- names, not prose. Translating
# them produces nonsense (openai/skills became 开放性/技能), so titles from this
# kind are left alone; the repo description in the body still gets translated.
_TITLE_IS_IDENTIFIER_KINDS = {FeedKind.github_trending}

_RANK_PREFIX = re.compile(r"^#\d+\s+")


def _looks_like_identifier(title: str) -> bool:
    """A slug such as `owner/repo` or `some-package-name`, not a sentence."""
    core = _RANK_PREFIX.sub("", title).strip()
    return bool(core) and " " not in core and ("/" in core or "-" in core or "_" in core)


def should_translate_title(kind: FeedKind, title: str) -> bool:
    if kind in _TITLE_IS_IDENTIFIER_KINDS:
        return False
    return not _looks_like_identifier(title)

# Measured: 20 consecutive calls at 0.3s spacing all returned 200. Half a second
# leaves margin without making a batch crawl.
DELAY_SECONDS = 0.5


def translate_pending(db: Session, conf: dict, limit: int, max_chars: int) -> dict[str, int]:
    target = str(conf.get("translate_target_lang") or "zh-CN")
    provider = str(conf.get("translate_provider") or "none").lower()
    if provider == "none":
        return {"translated": 0, "skipped": 0, "failed": 0}

    rows = db.execute(
        select(Entry, Feed.kind)
        .join(Feed, Feed.id == Entry.feed_id)
        .where(Entry.translated_at.is_(None))
        .order_by(Entry.published_at.desc())
        .limit(limit)
    ).all()

    translated = skipped = failed = 0
    for entry, kind in rows:
        body = (entry.content_text or "").strip()
        need_title = (
            bool(entry.title)
            and should_translate_title(kind, entry.title)
            and not already_in_target(entry.title, target)
        )
        need_body = bool(body) and not already_in_target(body, target)

        if not need_title and not need_body:
            entry.translated_at = datetime.now(timezone.utc)
            skipped += 1
            continue

        try:
            if need_title:
                entry.title_translated = translate(entry.title, target, conf)[:900]
                time.sleep(DELAY_SECONDS)
            if need_body:
                entry.translation = translate(body[:max_chars], target, conf)
                time.sleep(DELAY_SECONDS)
        except TranslationUnavailable as exc:
            # Leave translated_at NULL so this entry is retried next pass, and
            # stop: pushing more requests at a rate limiter only deepens it.
            failed += 1
            logger.warning("auto-translate stopped after failure: %s", exc)
            break

        entry.translated_at = datetime.now(timezone.utc)
        translated += 1

    if translated or skipped or failed:
        logger.info(
            "auto-translate pass: translated=%d skipped=%d failed=%d",
            translated, skipped, failed,
        )
    return {"translated": translated, "skipped": skipped, "failed": failed}


def pending_count(db: Session) -> int:
    return db.scalar(select(func.count(Entry.id)).where(Entry.translated_at.is_(None))) or 0
