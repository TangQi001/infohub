"""X keyword search, for the demand radar.

The `twitter` kind follows accounts through an RSS bridge; this one searches.
X has no free search API, so it goes through twscrape (MIT), which speaks the
same internal GraphQL the web app does, logged in as one real account.

Only the account's `auth_token` cookie is configured. X hands out the matching
`ct0` (its CSRF token) to any request that carries a valid auth_token, so the
collector fetches it itself on first use -- one secret to paste instead of two.

The feed's external_id is the search query, operators and all:

    "is there a tool" -filter:links -filter:replies lang:en

Quoted phrases are checked again against the tweet text: X's phrase search
also matches quoted tweets and link cards, and those hits are rarely the
author asking for anything.

Measured 2026-09-30 through the egress proxy: ten queries, ~20 tweets each,
no throttling. twscrape's default on a rate limit is to sleep until the
account unlocks (up to 15 minutes, inside a worker pass). That is switched off
here: the first refusal stops the rest of the pass and says so on the feed.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import timezone
from pathlib import Path
from urllib.parse import quote

import httpx

from ..config import settings
from ..models import Feed
from .base import USER_AGENT, Collector, EntryDraft, TransientFetchError

logger = logging.getLogger(__name__)

ACCOUNT = "radar"
QUERY_TIMEOUT = 90.0
_WS = re.compile(r"\s+")
_OPERATORS = re.compile(r"\s*-?(filter|lang|min_\w+|since|until):\S+")


def _clean(text: str | None, limit: int = 3000) -> str:
    return _WS.sub(" ", text or "").strip()[:limit]


class XSearchCollector(Collector):
    kind = "x_search"
    pace_seconds = 6.0
    timeout = QUERY_TIMEOUT
    min_gap_key = "x_search_interval_minutes"

    def __init__(self, auth_token: str, per_query: int = 20, data_dir: str = "/data") -> None:
        self.auth_token = auth_token.strip()
        self.per_query = max(1, min(per_query, 100))
        self.db_path = str(Path(data_dir) / "x-accounts.db")
        # One refusal ends the pass: the next query would hit the same wall.
        self.walled: str | None = None

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        if not self.auth_token:
            raise TransientFetchError("没填 X 账号的 auth_token（设置 → 需求雷达），这类源不抓取")
        if self.walled:
            raise TransientFetchError(f"本轮已停：{self.walled}")
        query = (feed.external_id or "").strip()
        if not query:
            raise ValueError("X 搜索源要填搜索词")
        if not feed.site_url:
            feed.site_url = "https://x.com/search?f=live&q=" + quote(query, safe="")
        try:
            return asyncio.run(asyncio.wait_for(self._search(query), QUERY_TIMEOUT))
        except TransientFetchError as exc:
            self.walled = str(exc)
            raise
        except asyncio.TimeoutError as exc:
            self.walled = f"{int(QUERY_TIMEOUT)} 秒没返回，多半被限流"
            raise TransientFetchError(self.walled) from exc

    async def _search(self, query: str) -> list[EntryDraft]:
        # Imported here so the api container, which never searches, does not
        # pay for it at startup.
        from twscrape import API
        from twscrape.accounts_pool import NoAccountError

        api = API(self.db_path, proxy=settings.proxy_or_none, raise_when_no_account=True)
        await self._ensure_account(api)

        phrases = [p.lower() for p in re.findall(r'"([^"]+)"', query)]
        label = _OPERATORS.sub("", query).strip()
        drafts: list[EntryDraft] = []
        got = 0
        try:
            async for tw in api.search(query, limit=self.per_query):
                got += 1
                if getattr(tw, "retweetedTweet", None):
                    continue  # someone else's words
                text = _clean(tw.rawContent)
                if not all(p in text.lower() for p in phrases):
                    continue
                draft = EntryDraft(
                    external_id=f"x:{tw.id}",
                    title=_clean(text, 120),
                    url=tw.url,
                    author=tw.user.username if tw.user else None,
                    content_text=_clean(
                        f"[X · 搜「{label}」] {text} "
                        f"(赞 {tw.likeCount}, 回复 {tw.replyCount}, 转 {tw.retweetCount})"
                    ),
                )
                if tw.date:
                    draft.published_at = tw.date.astimezone(timezone.utc)
                drafts.append(draft)
        except NoAccountError as exc:
            raise TransientFetchError(f"X 账号不可用（被锁或限流）：{exc}") from exc
        if got == 0:
            # A restricted account gets empty results rather than an error.
            logger.warning("x_search returned nothing for %r", query)
        return drafts

    async def _ensure_account(self, api) -> None:
        for acc in await api.pool.get_all():
            if acc.username == ACCOUNT and acc.active and acc.cookies.get("auth_token") == self.auth_token:
                return
        # First run, or the token was changed in Settings: mint a fresh ct0.
        ct0 = await asyncio.to_thread(self._ct0)
        await api.pool.add_account_cookies(ACCOUNT, f"auth_token={self.auth_token}; ct0={ct0}")

    def _ct0(self) -> str:
        with httpx.Client(proxy=settings.proxy_or_none, timeout=30, follow_redirects=True,
                          headers={"User-Agent": USER_AGENT}) as client:
            client.cookies.set("auth_token", self.auth_token, domain=".x.com")
            resp = client.get("https://x.com/home")
            ct0 = client.cookies.get("ct0")
        if not ct0:
            raise TransientFetchError(
                f"用 auth_token 换不到 ct0（HTTP {resp.status_code}，停在 {resp.url}），token 可能已失效"
            )
        return ct0
