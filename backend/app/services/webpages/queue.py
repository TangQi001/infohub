"""Durable page queue; network and browser work never hold database locks."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ...models import Entry, Feed, FeedKind
from ..translate import article_text
from . import AUTO_KINDS, Article, PageFetchError
from .network import validate_url


@dataclass(frozen=True)
class Job:
    entry_id: int
    url: str
    attempt: int
    started_at: datetime


def enqueue(db: Session, entry: Entry, *, force: bool = False, priority: int = 100) -> None:
    if not entry.url:
        raise PageFetchError("这条内容没有原网页链接")
    validate_url(entry.url, resolve=False)
    now = datetime.now(timezone.utc)
    if entry.page_status == "running" and entry.page_attempted_at:
        started = entry.page_attempted_at.replace(tzinfo=timezone.utc) if entry.page_attempted_at.tzinfo is None else entry.page_attempted_at
        if now - started < timedelta(minutes=3):
            return
    if entry.page_status == "pending":
        entry.page_priority = max(entry.page_priority or 0, priority)
        return
    if not force and entry.page_status in {"ready", "failed"}:
        return
    entry.page_status = "pending"
    entry.page_error = None
    entry.page_attempts = 0
    entry.page_retry_at = None
    entry.page_priority = priority


def prefetch(db: Session, *, per_feed: int = 2) -> int:
    """Warm the latest articles from every active public website subscription."""
    count = 0
    feeds = db.scalars(select(Feed).where(Feed.kind.in_([FeedKind(k) for k in AUTO_KINDS]), Feed.is_active.is_(True))).all()
    for feed in feeds:
        entries = db.scalars(select(Entry).where(Entry.feed_id == feed.id, Entry.url.is_not(None))
                             .order_by(Entry.published_at.desc(), Entry.id.desc()).limit(per_feed)).all()
        for entry in entries:
            if entry.page_status is not None:
                continue
            try:
                enqueue(db, entry, priority=0)
                count += 1
            except PageFetchError:
                continue
    return count


def claim(db: Session, *, entry_id: int | None = None, github_only: bool = False) -> Job | None:
    now = datetime.now(timezone.utc)
    query = select(Entry).where(or_(
        Entry.page_status == "pending",
        and_(Entry.page_status == "failed", Entry.page_retry_at <= now, Entry.page_attempts < 3),
        and_(Entry.page_status == "running", Entry.page_attempted_at < now - timedelta(minutes=3)),
    ))
    if entry_id is not None:
        query = query.where(Entry.id == entry_id)
    if github_only:
        query = query.join(Feed).where(Feed.kind == FeedKind.github_trending)
    row = db.scalar(query.order_by(Entry.page_priority.desc(), Entry.page_attempted_at.asc().nullsfirst(), Entry.id.desc())
        .with_for_update(of=Entry, skip_locked=True).limit(1))
    if row is None:
        return None
    row.page_status = "running"
    row.page_attempted_at = now
    row.page_attempts = (row.page_attempts or 0) + 1
    row.page_error = None
    row.page_retry_at = None
    return Job(row.id, row.url or "", row.page_attempts, now)


def complete(db: Session, job: Job, article: Article | None = None, error: PageFetchError | None = None) -> None:
    row = db.scalar(select(Entry).where(Entry.id == job.entry_id).with_for_update())
    started_at = row.page_attempted_at.replace(tzinfo=timezone.utc) if row and row.page_attempted_at and row.page_attempted_at.tzinfo is None else row.page_attempted_at if row else None
    if row is None or row.page_status != "running" or started_at != job.started_at or row.url != job.url:
        return
    if error is not None:
        row.page_status = "failed"
        row.page_error = str(error)[:2000]
        if error.retryable and job.attempt < 3:
            row.page_retry_at = datetime.now(timezone.utc) + timedelta(minutes=5 * job.attempt)
        return
    if article is None:
        raise ValueError("Missing article result")
    feed_text = article_text(row.content_text, row.content_html)
    previous_text = row.page_content_text or feed_text
    # Keep an already complete publisher-provided body if extraction is shorter.
    if len(feed_text) > max(800, len(article.text) * 1.5):
        row.page_content_html, row.page_content_text = row.content_html, feed_text
        row.page_method = "feed"
    else:
        row.page_content_html, row.page_content_text = article.html, article.text
        row.page_method = f"{article.method}:{article.adapter}"[:80]
    if row.page_content_text != previous_text:
        row.summary = None
        if row.ai_page_status == "ready":
            row.ai_page_status = "stale"
        if row.translation:
            # Preserve the old translation for reference but mark it incomplete.
            row.translation_source_chars = 0
        # 抓到完整正文后让后台翻译重新考虑这一条。以前只有「已有译文」才重置：
        # 订阅源只给了一行简介 / 没有正文时，翻译环节直接标记「已处理」，
        # 之后抓到的 README 就再也没人提前翻译，只能打开详情页再现翻。
        row.translated_at = None
    row.page_status = "ready"
    row.page_final_url = article.url[:2000]
    row.page_fetched_at = datetime.now(timezone.utc)
    row.page_error = None
    row.page_retry_at = None
