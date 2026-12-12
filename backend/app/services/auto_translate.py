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
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Entry, Feed, FeedKind
from .translate import TranslationUnavailable, already_in_target, article_text, single_ai_call, translate, translate_article
from .webpages import effective_content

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

_META_LINE = re.compile(r"^[^\n]*★[^\n]*$")


def identifier_gloss(title: str, translation: str | None, limit: int = 40) -> str | None:
    """`#4 owner/repo` stays verbatim; append the first line of the translated
    description so the heading reads in Chinese without machine-translating the name."""
    for line in (translation or "").splitlines():
        line = line.strip()
        if line and not _META_LINE.match(line):
            line = line if len(line) <= limit else line[:limit].rstrip("，,。 ") + "…"
            return f"{title} · {line}"
    return None


# GitHub 热榜条目刚入库时只有一句简介，README 由另一条通道随后几十秒内抓来。
# 太早翻译只译了简介，README 到了又得整篇重译；所以刚入库、README 还没到的先等一等，
# 超过这个时长仍没抓到（失败 / 没开网页抓取）就不再等，照常翻译。
PAGE_WAIT = timedelta(minutes=10)
_PAGE_WAIT_KINDS = {FeedKind.github_trending}


def awaiting_page(entry: Entry, kind: FeedKind, now: datetime | None = None) -> bool:
    if kind not in _PAGE_WAIT_KINDS or entry.page_status in {"ready", "failed"}:
        return False
    first_seen = entry.fetched_at
    if first_seen is None:
        return False
    if first_seen.tzinfo is None:
        first_seen = first_seen.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) - first_seen < PAGE_WAIT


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
        .where(Entry.translated_at.is_(None), Entry.feed_id.in_(_paid_feeds()))
        .order_by(Entry.published_at.desc())
        .limit(limit)
    ).all()

    translated = skipped = failed = 0
    for entry, kind in rows:
        if awaiting_page(entry, kind):
            continue
        html, text = effective_content(entry)
        body = article_text(text, html)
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
            # The AI provider translates the whole article once so opening it later
            # finds a complete cache; free providers keep the per-pass character cap.
            ai = single_ai_call(conf)
            source = body if ai else body[:max(1, max_chars)]
            if ai:
                title_tr, body_tr = translate_article(
                    entry.title, source if need_body else "", target, conf, want_title=need_title,
                )
            else:
                title_tr = translate(entry.title, target, conf) if need_title else None
                body_tr = translate(source, target, conf) if need_body else ""
            if need_title and title_tr:
                entry.title_translated = title_tr[:900]
            if need_body:
                entry.translation = body_tr
                entry.translation_source_chars = len(source)
                entry.translation_target_lang = target
            if kind in _TITLE_IS_IDENTIFIER_KINDS and need_body and not entry.title_translated:
                entry.title_translated = identifier_gloss(entry.title, body_tr)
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
    return db.scalar(select(func.count(Entry.id)).where(Entry.translated_at.is_(None), Entry.feed_id.in_(_paid_feeds()))) or 0


def _paid_feeds():
    """后台自动翻译只做管理员 / 创作者订了的源：免费用户的源不在后台烧翻译额度（手动点翻译照样能用）。"""
    from ..models import FeedSubscription
    from .tenancy import privileged_users
    return select(FeedSubscription.feed_id).where(FeedSubscription.user_id.in_(privileged_users()))
