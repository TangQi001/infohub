"""Shared collector machinery.

A collector implements `fetch(feed) -> list[EntryDraft]` and nothing else.
Deduplication, upserting, error bookkeeping and back-off all live here so every
source behaves the same way.
"""
from __future__ import annotations

import ipaddress
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Entry, Feed

logger = logging.getLogger(__name__)

# A browser UA, not a polite bot string. Measured: ruanyifeng.com and
# bearblog.dev both answer 403 to an unrecognised agent and 200 to this, and
# they are ordinary public feeds -- an honest identifier just loses content.
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Some hosts answer 419 to anything that looks like a browser but has no
# cookies. Measured on news.ycombinator.com/rss from this host: the Chrome UA
# above is refused 6/6 while a plain product token is accepted 20/20. The
# browser UA is still the right default (ruanyifeng.com and bearblog.dev 403
# without it), so this is an opt-in escape hatch rather than a replacement.
NEUTRAL_USER_AGENT = "infohub/1.0 (+rss reader)"


@dataclass(slots=True)
class EntryDraft:
    """A source-agnostic item, before it becomes a database row."""

    external_id: str
    title: str = ""
    url: str | None = None
    author: str | None = None
    content_html: str | None = None
    content_text: str | None = None
    published_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def normalised(self) -> "EntryDraft":
        # Postgres rejects NUL bytes in text columns; feeds do occasionally
        # carry them.
        def clean(v: str | None, limit: int | None = None) -> str | None:
            if v is None:
                return None
            v = v.replace("\x00", "")
            return v[:limit] if limit else v

        self.external_id = (clean(self.external_id, 500) or "").strip()
        self.title = (clean(self.title, 600) or "").strip()
        self.url = clean(self.url, 2000)
        self.author = clean(self.author, 300)
        self.content_html = clean(self.content_html)
        self.content_text = clean(self.content_text)
        if self.published_at.tzinfo is None:
            self.published_at = self.published_at.replace(tzinfo=timezone.utc)
        return self


def _is_internal(url: str) -> bool:
    """True for hosts that live on the local network, not the internet.

    A sidecar such as a self-hosted RSSHub is reached at http://rsshub:1200/,
    which must NOT go through the egress proxy -- the proxy has no route to a
    Docker service name and the request would simply fail.
    """
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return True
    # A sidecar running on the Docker host itself (e.g. xiaohongshu-mcp as a
    # systemd service). It has dots, so the checks below would send it through
    # the egress proxy, which cannot reach the host's own ports.
    if host == "host.docker.internal":
        return True
    # Bare service names ("rsshub", "db") have no dot.
    if "." not in host:
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def http_client(timeout: float = 20.0, url: str | None = None) -> httpx.Client:
    proxy = settings.proxy_or_none
    if url and _is_internal(url):
        proxy = None
    return httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
        proxy=proxy,
    )


class TransientFetchError(RuntimeError):
    """A refusal that says "not now", not "never".

    Rate limiting is the case that matters. `run_collector` disables a feed
    after ten consecutive failures, which is right for a dead URL and wrong for
    a 429: measured against Reddit from this host, a first request returns 200
    and the next one a minute later returns 429, so a handful of ordinary passes
    would trip the counter and silently switch every Reddit feed off. Raising
    this instead records the reason without moving the counter.
    """


class Collector:
    """Base class. Subclasses set `kind` and implement `fetch`."""

    kind: str = ""

    # Seconds to wait for the source. Fine for a static feed file, but a
    # collector that goes through a bridge which fetches upstream on demand
    # needs far more -- see TwitterCollector.
    timeout: float = 20.0

    # Seconds to wait between two feeds of this kind in the same pass. Zero for
    # sources that do not care; Reddit does care, a lot.
    pace_seconds: float = 0.0

    # Settings key of this kind's interval, for sources that must not be asked
    # more often than that no matter what. Scheduler passes are anchored at
    # worker start, so without this every restart (a deploy, a reboot) is an
    # extra round -- harmless for RSS, a spent daily search quota on a logged-in
    # account for X or 小红书. None means "fetch whenever the pass comes round".
    min_gap_key: str | None = None

    def fetch(self, feed: Feed) -> list[EntryDraft]:  # pragma: no cover - interface
        raise NotImplementedError


def upsert_entries(db: Session, feed: Feed, drafts: list[EntryDraft]) -> int:
    """Insert drafts that are new to this feed. Returns the number inserted.

    Existing entries are left untouched on purpose: re-fetching a feed must not
    resurrect something the user already read, and publishers rewrite content
    more often than you would hope.
    """
    if not drafts:
        return 0

    drafts = [d.normalised() for d in drafts if d.external_id]
    if not drafts:
        return 0

    ids = {d.external_id for d in drafts}
    existing = set(
        db.execute(
            select(Entry.external_id).where(
                Entry.feed_id == feed.id, Entry.external_id.in_(ids)
            )
        ).scalars()
    )

    inserted = 0
    seen: set[str] = set()
    for d in drafts:
        if d.external_id in existing or d.external_id in seen:
            continue
        seen.add(d.external_id)
        db.add(
            Entry(
                feed_id=feed.id,
                external_id=d.external_id,
                title=d.title,
                url=d.url,
                author=d.author,
                content_html=d.content_html,
                content_text=d.content_text,
                published_at=d.published_at,
            )
        )
        inserted += 1

    return inserted


def fetched_recently(collector: Collector, feed: Feed, conf: dict) -> bool:
    """True if this feed was fetched within ~90% of its kind's interval.

    Only for collectors that set `min_gap_key`. The 10% slack keeps a daily
    source on roughly the same hour instead of drifting later by a few minutes
    every day.
    """
    if not collector.min_gap_key or feed.last_fetched_at is None:
        return False
    minutes = max(int(conf.get(collector.min_gap_key) or 0), 1)
    last = feed.last_fetched_at
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - last).total_seconds() < minutes * 60 * 0.9


def run_collector(db: Session, collector: Collector, feed: Feed) -> int:
    """Fetch one feed, record success or failure, return entries added."""
    try:
        drafts = collector.fetch(feed)
        added = upsert_entries(db, feed, drafts)
        feed.last_fetched_at = datetime.now(timezone.utc)
        feed.last_error = None
        feed.error_count = 0
        logger.info("fetched feed=%s kind=%s added=%d", feed.id, feed.kind, added)
        return added
    except TransientFetchError as exc:
        # Visible in the UI so a permanently throttled source is not a mystery,
        # but deliberately not counted: see TransientFetchError.
        feed.last_error = f"暂时不可用：{exc}"[:2000]
        logger.info("fetch throttled feed=%s: %s", feed.id, exc)
        return 0
    except httpx.TransportError as exc:
        # Same class of "not now" as above, caught here as a safety net because
        # every collector that does not wrap its own transport errors would
        # otherwise be parked for good after ten ordinary proxy hiccups. That is
        # exactly what happened on 2026-11-01: 22 X feeds and the HN RSS feed
        # were switched off by a bad evening on the egress proxy, not by dead
        # sources. Does not touch `last_fetched_at`, so the next pass retries.
        feed.last_error = f"暂时不可用：网络连接失败（{type(exc).__name__}），下一轮自动重试"[:2000]
        logger.info("fetch transport-failed feed=%s: %s", feed.id, exc)
        return 0
    except Exception as exc:
        feed.last_fetched_at = datetime.now(timezone.utc)
        feed.last_error = f"{type(exc).__name__}: {exc}"[:2000]
        feed.error_count += 1
        # Ten consecutive failures is a dead feed, not a blip. Park it rather
        # than burning a request slot every cycle forever.
        if feed.error_count >= 10:
            feed.is_active = False
            logger.warning("feed=%s disabled after %d failures", feed.id, feed.error_count)
        logger.warning("fetch failed feed=%s: %s", feed.id, exc)
        return 0
