"""Hacker News collector.

Uses the Algolia search API rather than the Firebase one: Algolia returns whole
stories in a single request, where Firebase needs one call per item id (500+
round trips for a front page refresh).

The feed's external_id selects the query: "front_page", "story" (newest),
or "story:N" to only keep stories at or above N points. For the demand radar,
"search:<words>" is a newest-first full-text search over stories and
"ask:<words>" the same restricted to Ask HN, which is where people ask for
tools (ask:"is there a tool").
"""
from __future__ import annotations

from datetime import datetime, timezone

import httpx

from ..models import Feed
from .base import Collector, EntryDraft, TransientFetchError, http_client

API = "https://hn.algolia.com/api/v1"
ITEM_URL = "https://news.ycombinator.com/item?id={}"


class HackerNewsCollector(Collector):
    kind = "hackernews"

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        spec, _, threshold = (feed.external_id or "front_page").partition(":")
        spec = spec.strip() or "front_page"
        min_points = int(threshold) if threshold.strip().isdigit() else 0

        if spec in ("search", "ask"):
            query = threshold.strip()
            if not query:
                raise ValueError(f"{spec}: 后面要跟搜索词")
            min_points = 0
            endpoint = f"{API}/search_by_date"
            # advancedSyntax makes "quoted phrases" exact. Without it Algolia
            # drops "is there a" as stop words and `ask:is there a tool` becomes
            # every Ask HN that mentions "tool" (measured: most of 50 hits were
            # unrelated). The preset quotes its phrases for this reason.
            params = {
                "query": query, "tags": "ask_hn" if spec == "ask" else "story",
                "hitsPerPage": "50", "advancedSyntax": "true",
            }
        elif spec == "front_page":
            endpoint, params = f"{API}/search", {"tags": "front_page"}
        else:
            endpoint, params = f"{API}/search_by_date", {"tags": "story", "hitsPerPage": "100"}
        if min_points:
            params["numericFilters"] = f"points>={min_points}"

        try:
            with http_client() as client:
                resp = client.get(endpoint, params=params)
                resp.raise_for_status()
                payload = resp.json()
        except httpx.TransportError as exc:
            # A dropped connection through the egress proxy (measured: dozens of
            # SSL EOFs an hour on a bad evening) is not a dead feed; do not let
            # it count toward the ten failures that switch a feed off.
            raise TransientFetchError(f"连接 Hacker News 失败：{exc}") from exc

        if not feed.site_url:
            feed.site_url = "https://news.ycombinator.com/"

        drafts: list[EntryDraft] = []
        for hit in payload.get("hits", []):
            object_id = hit.get("objectID")
            if not object_id:
                continue

            discussion = ITEM_URL.format(object_id)
            # Prefer the linked article; Ask HN / Show HN posts have no url.
            target = hit.get("url") or discussion
            points = hit.get("points") or 0
            comments = hit.get("num_comments") or 0

            created = hit.get("created_at")
            try:
                published = datetime.fromisoformat(created.replace("Z", "+00:00"))
            except (AttributeError, ValueError):
                published = datetime.now(timezone.utc)

            body = hit.get("story_text") or hit.get("comment_text") or ""
            meta = f"{points} points · {comments} comments"
            html = (
                (f"<div>{body}</div>" if body else "")
                + f'<p><small>{meta}</small></p>'
                + f'<p><a href="{discussion}">Hacker News discussion</a></p>'
            )

            drafts.append(
                EntryDraft(
                    external_id=str(object_id),
                    title=hit.get("title") or hit.get("story_title") or "(untitled)",
                    url=target,
                    author=hit.get("author"),
                    content_html=html,
                    content_text=f"{body}\n\n{meta}".strip(),
                    published_at=published,
                )
            )
        return drafts
