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

twscrape is used only for what it still does well: the account store and its
HTTP client, and the x-client-transaction-id generator. The search request and
the response parsing are done here, because as of 2026-10 X

  * answers 404 to a GET on SearchTimeline (the web app POSTs it), which is what
    twscrape 0.20.1 and RSSHub's /twitter/keyword route both still send, and
  * returns tweets in a new snake_case shape that twscrape's parser turns into
    zero tweets without complaint.

Every non-200 is raised, never read as "no results": that silent zero is how
this source sat dead for a week with the feeds showing no error.

Measured 2026-09-30 through the egress proxy: ten queries, ~20 tweets each,
no throttling. twscrape's default on a rate limit is to sleep until the
account unlocks (up to 15 minutes, inside a worker pass). That is switched off
here: the first refusal stops the rest of the pass and says so on the feed.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

from ..config import settings
from ..models import Feed
from .base import USER_AGENT, Collector, EntryDraft, TransientFetchError

logger = logging.getLogger(__name__)

ACCOUNT = "radar"
QUERY_TIMEOUT = 90.0
# Last query id known to work. X rotates it now and then, so a 404 triggers a
# refresh from the web app's main.js (_discover_query_id); this is only the seed.
SEARCH_QUERY_ID = "ph2fARFabkwfxqmSKQ1OPw"
MAX_PAGES = 5
_WS = re.compile(r"\s+")
_QUERY_ID_RE = re.compile(r'queryId:"([^"]+)",operationName:"SearchTimeline"')
_MAIN_JS_RE = re.compile(r"https://[\w.-]+/responsive-web/client-web/main\.[\w]+\.js")
_OPERATORS = re.compile(r"\s*-?(filter|lang|min_\w+|since|until):\S+")


def _clean(text: str | None, limit: int = 3000) -> str:
    return _WS.sub(" ", text or "").strip()[:limit]


def _parse_page(data: dict) -> tuple[list[dict], str | None]:
    """Tweets and the next-page cursor out of one SearchTimeline response."""
    try:
        instructions = data["data"]["search_by_raw_query"]["search_timeline"]["timeline"]["instructions"]
    except (KeyError, TypeError):
        raise TransientFetchError("X 搜索返回了认不出的结构（接口可能又改版了）") from None
    tweets: list[dict] = []
    cursor = None
    for ins in instructions:
        for entry in ins.get("entries") or []:
            content = entry.get("content") or {}
            if content.get("cursorType") == "Bottom":
                cursor = content.get("value")
                continue
            item = content.get("itemContent") or {}
            if item.get("itemType") != "TimelineTweet":
                continue
            res = (item.get("tweet_results") or {}).get("result") or {}
            res = res.get("tweet") or res  # TweetWithVisibilityResults wraps the tweet
            legacy = res.get("legacy") or {}
            if not legacy:
                continue
            note = ((res.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {}
            user = (((res.get("core") or {}).get("user_results") or {}).get("result")) or {}
            screen = (user.get("core") or {}).get("screen_name") or (user.get("legacy") or {}).get("screen_name")
            try:
                at = datetime.strptime(legacy["created_at"], "%a %b %d %H:%M:%S %z %Y").astimezone(timezone.utc)
            except (KeyError, ValueError):
                at = None
            tweets.append({
                "id": res.get("rest_id") or legacy.get("id_str"),
                "text": note.get("text") or legacy.get("full_text"),
                "author": screen,
                "at": at,
                "retweet": bool(legacy.get("retweeted_status_result")),
                "likes": legacy.get("favorite_count", 0),
                "replies": legacy.get("reply_count", 0),
                "retweets": legacy.get("retweet_count", 0),
            })
    return tweets, cursor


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
        self.query_id = SEARCH_QUERY_ID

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
        from twscrape.api import GQL_FEATURES
        from twscrape.queue_client import XClIdGenStore

        api = API(self.db_path, proxy=settings.proxy_or_none)
        await self._ensure_account(api)
        acc = next(a for a in await api.pool.get_all() if a.username == ACCOUNT)
        client = acc.make_client(proxy=settings.proxy_or_none)

        phrases = [p.lower() for p in re.findall(r'"([^"]+)"', query)]
        label = _OPERATORS.sub("", query).strip()
        drafts: list[EntryDraft] = []
        got, cursor = 0, None
        try:
            for _ in range(MAX_PAGES):
                variables = {"rawQuery": query, "count": 20, "product": "Latest", "querySource": "typed_query"}
                if cursor:
                    variables["cursor"] = cursor
                data = await self._post(client, acc, XClIdGenStore, variables, GQL_FEATURES)
                tweets, cursor = _parse_page(data)
                for tw in tweets:
                    got += 1
                    if tw["retweet"]:
                        continue  # someone else's words
                    text = _clean(tw["text"])
                    if not all(p in text.lower() for p in phrases):
                        continue
                    draft = EntryDraft(
                        external_id=f"x:{tw['id']}",
                        title=_clean(text, 120),
                        url=f"https://x.com/{tw['author'] or 'i'}/status/{tw['id']}",
                        author=tw["author"],
                        content_text=_clean(
                            f"[X · 搜「{label}」] {text} "
                            f"(赞 {tw['likes']}, 回复 {tw['replies']}, 转 {tw['retweets']})"
                        ),
                    )
                    if tw["at"]:
                        draft.published_at = tw["at"]
                    drafts.append(draft)
                if got >= self.per_query or not cursor or not tweets:
                    break
        finally:
            await client.aclose()
        if got == 0:
            # A 200 with no tweets: a genuinely quiet query, or a restricted account.
            logger.warning("x_search returned nothing for %r", query)
        return drafts[: self.per_query]

    async def _post(self, client, acc, gen_store, variables: dict, features: dict) -> dict:
        """One SearchTimeline call. Retries once with a fresh query id on 404."""
        for attempt in (0, 1):
            op = f"{self.query_id}/SearchTimeline"
            path = f"/i/api/graphql/{op}"
            gen = await gen_store.get(acc.username, proxy=settings.proxy_or_none,
                                      cookies=acc.cookies, fresh=attempt > 0)
            rep = await client.request(
                "POST", "https://x.com" + path,
                json={"variables": variables, "features": features, "queryId": self.query_id},
                headers={"x-client-transaction-id": gen.calc("POST", path),
                         "content-type": "application/json"},
            )
            if rep.status_code == 200:
                return rep.json()
            if rep.status_code == 404 and attempt == 0:
                fresh_id = await asyncio.to_thread(self._discover_query_id)
                if fresh_id and fresh_id != self.query_id:
                    logger.warning("SearchTimeline query id %s -> %s", self.query_id, fresh_id)
                    self.query_id = fresh_id
                    continue
            break
        if rep.status_code in (401, 403):
            raise TransientFetchError(f"X 拒绝了搜索请求（HTTP {rep.status_code}），auth_token 可能已失效或账号被限")
        if rep.status_code == 429:
            raise TransientFetchError("X 搜索被限流（HTTP 429）")
        raise TransientFetchError(f"X 搜索接口返回 HTTP {rep.status_code}（接口可能又改版了）")

    def _discover_query_id(self) -> str | None:
        """Read the current SearchTimeline query id out of the web app's main.js."""
        try:
            with httpx.Client(proxy=settings.proxy_or_none, timeout=45, follow_redirects=True,
                              headers={"User-Agent": USER_AGENT}) as client:
                client.cookies.set("auth_token", self.auth_token, domain=".x.com")
                page = client.get("https://x.com/home").text
                for url in dict.fromkeys(_MAIN_JS_RE.findall(page)):
                    found = _QUERY_ID_RE.search(client.get(url).text)
                    if found:
                        return found.group(1)
        except httpx.HTTPError as exc:
            logger.warning("query id discovery failed: %s", exc)
        return None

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
