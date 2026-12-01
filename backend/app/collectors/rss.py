"""RSS / Atom collector.

Handles the existing subscriptions unchanged -- feedparser copes with the
malformed feeds real publishers ship.
"""
from __future__ import annotations

import hashlib
import re
import time

import httpx
from datetime import datetime, timezone
from time import mktime

import feedparser

from ..models import Feed
from .base import Collector, EntryDraft, NEUTRAL_USER_AGENT, TransientFetchError, http_client

_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(html: str | None) -> str:
    if not html:
        return ""
    text = _TAG_RE.sub(" ", html)
    return re.sub(r"\s+", " ", text).strip()


def _published(entry) -> datetime:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime.fromtimestamp(mktime(parsed), tz=timezone.utc)
            except (TypeError, ValueError, OverflowError):
                continue
    # No usable date: treat as "now" so it still surfaces, rather than dropping it.
    return datetime.now(timezone.utc)


def _content(entry) -> tuple[str | None, str | None]:
    html = None
    if entry.get("content"):
        html = entry["content"][0].get("value")
    if not html:
        html = entry.get("summary") or entry.get("description")
    return html, strip_html(html) or None


class RssCollector(Collector):
    kind = "rss"

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        # Fetch with our own client so proxy settings and the UA apply, then
        # hand the bytes to feedparser.
        # A dropped TLS connection or timeout does not mean the URL is dead.
        # Retry briefly, then leave the subscription enabled for the next pass.
        headers = None
        for attempt in range(3):
            try:
                with http_client(timeout=self.timeout, url=feed.external_id) as client:
                    resp = client.get(feed.external_id, headers=headers)
                    resp.raise_for_status()
                    parsed = feedparser.parse(resp.content)
                break
            except httpx.TransportError as exc:
                if attempt == 2:
                    raise TransientFetchError(
                        f"RSS 网络连接失败，下一轮自动重试（{type(exc).__name__}）"
                    ) from exc
                time.sleep(0.5 * (attempt + 1))
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                # 419 = "your cookies expired" from a handful of Django-ish hosts,
                # and news.ycombinator.com/rss answers it to every browser UA
                # while accepting a plain product token (measured 20/20). A
                # browser UA is still right for the rest of the web, so retry
                # once with the neutral one instead of giving the feed up.
                if code == 419 and headers is None:
                    headers = {"User-Agent": NEUTRAL_USER_AGENT}
                    continue
                if code in {408, 425, 429, 500, 502, 503, 504}:
                    raise TransientFetchError(
                        f"RSS 服务暂时不可用（HTTP {code}），下一轮自动重试"
                    ) from exc
                raise

        if parsed.bozo and not parsed.entries:
            raise RuntimeError(f"unparseable feed: {parsed.get('bozo_exception')}")

        # Adopt the feed's own title on first successful fetch.
        title = (parsed.feed or {}).get("title")
        if title and feed.title.startswith("http"):
            feed.title = title[:300]
        if not feed.site_url:
            feed.site_url = (parsed.feed or {}).get("link")

        drafts: list[EntryDraft] = []
        for item in parsed.entries:
            link = item.get("link")
            # Prefer the publisher's guid; fall back to the link, then a hash of
            # the title so items without either still dedupe.
            ext = item.get("id") or link or hashlib.sha1(
                (item.get("title") or "").encode("utf-8")
            ).hexdigest()
            html, text = _content(item)
            drafts.append(
                EntryDraft(
                    external_id=str(ext),
                    title=item.get("title") or "(untitled)",
                    url=link,
                    author=item.get("author"),
                    content_html=html,
                    content_text=text,
                    published_at=_published(item),
                )
            )
        return drafts
