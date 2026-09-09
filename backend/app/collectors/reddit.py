"""Reddit collector.

Reddit's `.json` endpoints are the ones every tutorial reaches for, and they no
longer work from a host like this: measured through the egress proxy,
`/r/SaaS/new.json` answers 403 with a full HTML bot wall, while
`/r/SaaS/new/.rss` answers 200 with real Atom. So this collector speaks Atom.

What that costs is score and comment count -- the Atom feed carries neither.
The selftext, which is what pain-point mining actually reads, comes through in
full. Upgrading to OAuth (a registered script app, client id + secret) would
bring the numbers back and lift the rate limit; the shape here does not change
if that happens, only `_fetch`.

Rate limiting is the thing to design around, not an edge case. Measured from
this host: the first request returns 200, and the next one 20 seconds later
returns 429, for at least a minute. Hence `pace_seconds`, and hence 429 being a
TransientFetchError rather than a failure that counts toward disabling a feed.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import quote

import feedparser
import httpx

from ..models import Feed
from .base import Collector, EntryDraft, TransientFetchError, http_client

BASE = "https://www.reddit.com"

SORTS = {"new", "hot", "top", "rising", "controversial", "best"}
WINDOWS = {"hour", "day", "week", "month", "year", "all"}

# Reddit appends its own footer to every Atom body: "submitted by /u/x", a link
# to the post and one to the comments. It is chrome, not content, and leaving it
# in means every pain-point prompt pays for it on every item.
_FOOTER = re.compile(
    r"&#32;\s*submitted by.*$|<!--\s*SC_ON\s*-->\s*&#32;\s*submitted by.*$",
    re.S | re.I,
)
_TAGS = re.compile(r"<[^>]+>")


class RedditCollector(Collector):
    kind = "reddit"

    # Reddit answers one request per roughly a minute from a shared egress IP.
    # Overshooting it does not fail loudly -- it just returns 429 and collects
    # nothing, which looks like a dead feed.
    pace_seconds = 75.0
    timeout = 30.0

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        url, site_url = self._url(feed.external_id or "")

        try:
            with http_client(timeout=self.timeout, url=url) as client:
                resp = client.get(url)
        except httpx.HTTPError as exc:
            raise TransientFetchError(f"连接 Reddit 失败：{exc}") from exc

        if resp.status_code == 429:
            raise TransientFetchError("Reddit 限流（429），下一轮再试")
        if resp.status_code == 403:
            # Measured: Reddit's anti-bot wall answers 403 with an HTML page.
            # A genuinely private subreddit also 403s, but it does so rarely and
            # the message below says which one to suspect.
            raise TransientFetchError("Reddit 拒绝了请求（403，多半是反爬墙或私密版块）")
        if resp.status_code >= 500:
            raise TransientFetchError(f"Reddit 服务端错误（{resp.status_code}）")
        resp.raise_for_status()

        parsed = feedparser.parse(resp.text)
        if not feed.site_url:
            feed.site_url = site_url

        drafts: list[EntryDraft] = []
        for item in parsed.entries:
            # Atom ids look like "t3_1warj0f" and are stable per post, which is
            # exactly the dedupe key upsert_entries wants.
            external_id = getattr(item, "id", "") or getattr(item, "link", "")
            if not external_id:
                continue

            html = ""
            if getattr(item, "content", None):
                html = item.content[0].get("value", "") or ""
            html = _FOOTER.sub("", html)

            text = _TAGS.sub(" ", html)
            text = re.sub(r"&#\d+;|&[a-z]+;", " ", text)
            text = re.sub(r"\s+", " ", text).strip()

            drafts.append(
                EntryDraft(
                    external_id=external_id,
                    title=getattr(item, "title", "") or "(untitled)",
                    url=getattr(item, "link", None),
                    author=(getattr(item, "author", "") or "").lstrip("/").removeprefix("u/") or None,
                    content_html=html or None,
                    content_text=text or None,
                    published_at=_published(item),
                )
            )
        return drafts

    @staticmethod
    def _url(external_id: str) -> tuple[str, str]:
        """Turn a feed's external_id into a request URL and a site URL.

            SaaS                    -> r/SaaS, newest
            SaaS:hot                -> r/SaaS, hot
            Entrepreneur:top:week   -> r/Entrepreneur, top of the week
            search:is there a tool  -> site-wide search, newest first
        """
        spec = external_id.strip().lstrip("/")
        if not spec:
            raise ValueError("Reddit 源需要填版块名，例如 SaaS 或 Entrepreneur:top:week")

        if spec.lower().startswith("search:"):
            query = spec.split(":", 1)[1].strip()
            if not query:
                raise ValueError("search: 后面要跟搜索词")
            q = quote(query, safe="")
            return (
                f"{BASE}/search/.rss?q={q}&sort=new&limit=50",
                f"{BASE}/search/?q={q}",
            )

        parts = [p.strip() for p in spec.split(":")]
        sub = parts[0].removeprefix("r/")
        sort = (parts[1].lower() if len(parts) > 1 and parts[1] else "new")
        if sort not in SORTS:
            raise ValueError(f"不认识的排序 {sort!r}，可用：{', '.join(sorted(SORTS))}")

        url = f"{BASE}/r/{quote(sub, safe='')}/{sort}/.rss?limit=50"
        if len(parts) > 2 and parts[2]:
            window = parts[2].lower()
            if window not in WINDOWS:
                raise ValueError(f"不认识的时间窗 {window!r}，可用：{', '.join(sorted(WINDOWS))}")
            url += f"&t={window}"
        return url, f"{BASE}/r/{sub}/"


def _published(item) -> datetime:
    for key in ("published_parsed", "updated_parsed"):
        stamp = getattr(item, key, None)
        if stamp:
            # Atom times are UTC; feedparser hands back a naive struct_time.
            return datetime(*stamp[:6], tzinfo=timezone.utc)
    return datetime.now(timezone.utc)
