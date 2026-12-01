"""X keyword search, for the demand radar.

The `twitter` kind follows accounts' timelines; this one searches. Both go
through collectors/xweb.py, which speaks the web app's own GraphQL as one real
account (only its `auth_token` is configured; the matching `ct0` is fetched on
first use).

The feed's external_id is the search query, operators and all:

    "is there a tool" -filter:links -filter:replies lang:en

Quoted phrases are checked again against the tweet text: X's phrase search
also matches quoted tweets and link cards, and those hits are rarely the
author asking for anything.

Measured 2026-09-30 through the egress proxy: ten queries, ~20 tweets each,
no throttling. The first refusal stops the rest of the pass and says so on the
feed, instead of sleeping until the account unlocks inside a worker pass.
"""
from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import quote

from ..models import Feed
from .base import Collector, EntryDraft, TransientFetchError
from .xweb import XWeb, clean, walk_tweets

logger = logging.getLogger(__name__)

QUERY_TIMEOUT = 90.0
MAX_PAGES = 5
_OPERATORS = re.compile(r"\s*-?(filter|lang|min_\w+|since|until):\S+")


def _instructions(data: dict) -> list:
    try:
        return data["data"]["search_by_raw_query"]["search_timeline"]["timeline"]["instructions"]
    except (KeyError, TypeError):
        # 2026-11-26：X 给被封的账号关掉了搜索（时间线还能看），回的是空 search_timeline 加一条
        # "ProductDisabled: Closed gate ... (LatestTabSrpDenySuspendedUsers)"。以前一律报「改版了」，
        # 让人去查接口；把 X 自己的错误说出来，才知道该换的是账号。
        messages = " ".join(str(e.get("message") or "") for e in (data or {}).get("errors") or [] if isinstance(e, dict))
        if "SuspendedUsers" in messages:
            raise TransientFetchError(
                "X 搜索不可用：用来抓取的 X 账号被封了（X 不给被封账号搜索），"
                "到「设置 → 需求雷达」换一个正常账号的 auth_token"
            ) from None
        if messages:
            raise TransientFetchError(f"X 搜索被拒绝：{messages[:300]}") from None
        raise TransientFetchError("X 搜索返回了认不出的结构（接口可能又改版了）") from None


class XSearchCollector(Collector):
    kind = "x_search"
    pace_seconds = 6.0
    timeout = QUERY_TIMEOUT
    min_gap_key = "x_search_interval_minutes"

    def __init__(self, auth_token: str, per_query: int = 20, data_dir: str = "/data") -> None:
        self.auth_token = auth_token.strip()
        self.per_query = max(1, min(per_query, 100))
        self.data_dir = data_dir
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
        phrases = [p.lower() for p in re.findall(r'"([^"]+)"', query)]
        label = _OPERATORS.sub("", query).strip()
        drafts: list[EntryDraft] = []
        got, cursor = 0, None
        async with XWeb(self.auth_token, self.data_dir) as x:
            for _ in range(MAX_PAGES):
                variables = {"rawQuery": query, "count": 20, "product": "Latest", "querySource": "typed_query"}
                if cursor:
                    variables["cursor"] = cursor
                tweets, cursor = walk_tweets(_instructions(await x.gql("SearchTimeline", variables)))
                for tw in tweets:
                    got += 1
                    if tw.retweet:
                        continue  # someone else's words
                    text = clean(tw.text)
                    if not all(p in text.lower() for p in phrases):
                        continue
                    draft = EntryDraft(
                        external_id=f"x:{tw.id}",
                        title=clean(text, 120),
                        url=f"https://x.com/{tw.author or 'i'}/status/{tw.id}",
                        author=tw.author,
                        content_text=clean(
                            f"[X · 搜「{label}」] {text} "
                            f"(赞 {tw.likes}, 回复 {tw.replies}, 转 {tw.retweets})"
                        ),
                    )
                    if tw.at:
                        draft.published_at = tw.at
                    drafts.append(draft)
                if got >= self.per_query or not cursor or not tweets:
                    break
        if got == 0:
            # A 200 with no tweets: a genuinely quiet query, or a restricted account.
            logger.warning("x_search returned nothing for %r", query)
        return drafts[: self.per_query]
