"""X 网页版接口的客户端（2026-10-10）：搜索（x_search）和账号时间线（twitter）共用。

用一个 X 账号的 auth_token（设置 → 需求雷达 → X 账号 auth_token）直接调 x.com 网页版自己调的 GraphQL 接口，
不再经 RSSHub。twscrape 只用到它的账号库、HTTP 客户端和 x-client-transaction-id 生成器；
请求本身和解析都在这里，因为 2026-10 起 X：

  * SearchTimeline 只认 POST（网页版就是 POST 的），twscrape 0.20.1 和 RSSHub 还在 GET → 404；
  * 返回的推文换成了新结构，twscrape 的解析器读出来是 0 条，而且不报错。

每个操作的 queryId 隔段时间会换：先用写死的种子值，404 了就从网页版 main.js 里现找一个。
任何非 200 都抛出来，绝不当成「没有结果」——这个源曾经因为那种静默的 0 条死了一周没人发现。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from ..config import settings
from .base import USER_AGENT, TransientFetchError

logger = logging.getLogger(__name__)

ACCOUNT = "radar"
# 已知能用的 queryId（种子）。X 会轮换，404 时 discover() 从 main.js 里重新找。
SEED_QUERY_IDS = {
    "SearchTimeline": "ph2fARFabkwfxqmSKQ1OPw",
    "UserByScreenName": "AMIBMjtxEEATh4z8V9GtRg",
    "UserTweets": "P4MigfQQcQgVgHNg1_H5lA",
}
# 网页版怎么发：SearchTimeline 是 POST，其余是 GET（2026-10 实测）。
METHODS = {"SearchTimeline": "POST"}
_MAIN_JS_RE = re.compile(r"https://[\w.-]+/responsive-web/client-web/main\.[\w]+\.js")
_WS = re.compile(r"\s+")

# 进程内缓存：每轮新建采集器，但 queryId 没必要每轮都重新找。
_query_ids: dict[str, str] = dict(SEED_QUERY_IDS)


def clean(text: str | None, limit: int = 3000) -> str:
    return _WS.sub(" ", text or "").strip()[:limit]


@dataclass
class Tweet:
    id: str
    text: str
    author: str | None          # screen_name
    author_name: str | None     # 显示名
    at: datetime | None
    retweet: bool
    rt_author: str | None       # 转推时原作者的显示名
    likes: int
    replies: int
    retweets: int
    media: list[str]
    links: list[str]


def _user(res: dict) -> dict:
    return (((res.get("core") or {}).get("user_results") or {}).get("result")) or {}


def _names(user: dict) -> tuple[str | None, str | None]:
    core, legacy = user.get("core") or {}, user.get("legacy") or {}
    return core.get("screen_name") or legacy.get("screen_name"), core.get("name") or legacy.get("name")


def _text(res: dict) -> str:
    note = ((res.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {}
    return note.get("text") or (res.get("legacy") or {}).get("full_text") or ""


def parse_tweet(res: dict) -> Tweet | None:
    res = res.get("tweet") or res  # TweetWithVisibilityResults 外面还包一层
    legacy = res.get("legacy") or {}
    if not legacy:
        return None
    screen, name = _names(_user(res))
    try:
        at = datetime.strptime(legacy["created_at"], "%a %b %d %H:%M:%S %z %Y").astimezone(timezone.utc)
    except (KeyError, ValueError):
        at = None
    text = _text(res)
    rt = ((legacy.get("retweeted_status_result") or {}).get("result")) or {}
    rt = rt.get("tweet") or rt
    rt_author = None
    if rt:
        _, rt_author = _names(_user(rt))
        text = _text(rt) or text  # 转推的正文用原文，不要被截断的「RT @x: …」
    src = (rt.get("legacy") if rt else None) or legacy
    media = [m.get("media_url_https") for m in ((src.get("extended_entities") or {}).get("media") or []) if m.get("media_url_https")]
    links = [u.get("expanded_url") for u in ((src.get("entities") or {}).get("urls") or []) if u.get("expanded_url")]
    return Tweet(
        id=str(res.get("rest_id") or legacy.get("id_str")),
        text=text, author=screen, author_name=name, at=at, retweet=bool(rt), rt_author=rt_author,
        likes=legacy.get("favorite_count", 0), replies=legacy.get("reply_count", 0),
        retweets=legacy.get("retweet_count", 0), media=media, links=links,
    )


def walk_tweets(instructions: list) -> tuple[list[Tweet], str | None]:
    """时间线 instructions 里所有推文（含置顶、对话模块里的）和下一页游标。"""
    tweets: list[Tweet] = []
    seen: set[str] = set()
    cursor = None

    def walk(o: Any) -> None:
        nonlocal cursor
        if isinstance(o, dict):
            if o.get("cursorType") == "Bottom":
                cursor = o.get("value")
                return
            if "tweet_results" in o:
                tw = parse_tweet((o.get("tweet_results") or {}).get("result") or {})
                if tw and tw.id not in seen:
                    seen.add(tw.id)
                    tweets.append(tw)
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(instructions)
    return tweets, cursor


class XWeb:
    """一个 X 账号的网页版会话。async 用法：`async with XWeb(token, data_dir) as x: await x.gql(...)`。"""

    def __init__(self, auth_token: str, data_dir: str = "/data") -> None:
        self.auth_token = auth_token.strip()
        self.db_path = str(Path(data_dir) / "x-accounts.db")
        self.acc = None
        self.client = None

    async def __aenter__(self) -> "XWeb":
        if not self.auth_token:
            raise TransientFetchError("没填 X 账号的 auth_token（设置 → 需求雷达），X 的源不抓取")
        # 用到时才 import：api 容器从不抓 X，不必在启动时付这个代价。
        from twscrape import API

        api = API(self.db_path, proxy=settings.proxy_or_none)
        await self._ensure_account(api)
        self.acc = next(a for a in await api.pool.get_all() if a.username == ACCOUNT)
        self.client = self.acc.make_client(proxy=settings.proxy_or_none)
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self.client is not None:
            await self.client.aclose()

    async def gql(self, op: str, variables: dict) -> dict:
        """调一次 GraphQL 操作。404 时换一个新找到的 queryId 再试一次。"""
        from twscrape.api import GQL_FEATURES
        from twscrape.queue_client import XClIdGenStore

        method = METHODS.get(op, "GET")
        rep = None
        for attempt in (0, 1):
            qid = _query_ids[op]
            path = f"/i/api/graphql/{qid}/{op}"
            gen = await XClIdGenStore.get(self.acc.username, proxy=settings.proxy_or_none,
                                          cookies=self.acc.cookies, fresh=attempt > 0)
            headers = {"x-client-transaction-id": gen.calc(method, path), "content-type": "application/json"}
            if method == "POST":
                rep = await self.client.request(
                    "POST", "https://x.com" + path,
                    json={"variables": variables, "features": GQL_FEATURES, "queryId": qid}, headers=headers,
                )
            else:
                rep = await self.client.get(
                    "https://x.com" + path, headers=headers,
                    params={"variables": json.dumps(variables), "features": json.dumps(GQL_FEATURES),
                            "fieldToggles": json.dumps({"withAuxiliaryUserLabels": False})},
                )
            if rep.status_code == 200:
                return rep.json()
            if rep.status_code == 404 and attempt == 0:
                found = await asyncio.to_thread(self.discover)
                if found.get(op) and found[op] != qid:
                    logger.warning("%s query id %s -> %s", op, qid, found[op])
                    _query_ids.update(found)
                    continue
            break
        code = rep.status_code if rep is not None else 0
        if code in (401, 403):
            msg = f"X 拒绝了请求（HTTP {code}），auth_token 可能已失效或账号被限"
            await asyncio.to_thread(mark_token_expired, self.auth_token, msg)
            raise TransientFetchError(msg)
        if code == 429:
            raise TransientFetchError("X 限流了（HTTP 429）")
        raise TransientFetchError(f"X 接口 {op} 返回 HTTP {code}（接口可能又改版了）")

    def discover(self) -> dict[str, str]:
        """从网页版 main.js 里读出各个操作现在的 queryId。"""
        out: dict[str, str] = {}
        try:
            with httpx.Client(proxy=settings.proxy_or_none, timeout=45, follow_redirects=True,
                              headers={"User-Agent": USER_AGENT}) as c:
                c.cookies.set("auth_token", self.auth_token, domain=".x.com")
                page = c.get("https://x.com/home").text
                for url in dict.fromkeys(_MAIN_JS_RE.findall(page)):
                    js = c.get(url).text
                    for op in SEED_QUERY_IDS:
                        m = re.search(r'queryId:"([^"]+)",operationName:"%s"' % op, js)
                        if m:
                            out[op] = m.group(1)
        except httpx.HTTPError as exc:
            logger.warning("query id discovery failed: %s", exc)
        return out

    async def _ensure_account(self, api) -> None:
        for acc in await api.pool.get_all():
            if acc.username == ACCOUNT and acc.active and acc.cookies.get("auth_token") == self.auth_token:
                return
        # 第一次用，或者设置里换了 token：换一个新的 ct0。
        ct0 = await asyncio.to_thread(self._ct0)
        await api.pool.add_account_cookies(ACCOUNT, f"auth_token={self.auth_token}; ct0={ct0}")

    def _ct0(self) -> str:
        with httpx.Client(proxy=settings.proxy_or_none, timeout=30, follow_redirects=True,
                          headers={"User-Agent": USER_AGENT}) as c:
            c.cookies.set("auth_token", self.auth_token, domain=".x.com")
            resp = c.get("https://x.com/home")
            ct0 = c.cookies.get("ct0")
        if not ct0:
            msg = f"用 auth_token 换不到 ct0（HTTP {resp.status_code}，停在 {resp.url}），token 可能已失效"
            mark_token_expired(self.auth_token, msg)
            raise TransientFetchError(msg)
        return ct0


def mark_token_expired(token: str, detail: str) -> int:
    """采集碰到 auth_token 失效（2026-12-05）：把用着这个令牌的管理员 X 采集号标成「已过期」，账号连接页上就看得到。

    只是记账：出什么错都吞掉，不能因为这个把采集本身弄挂。返回标了几个号。"""
    if not token:
        return 0
    try:
        from ..db import session_scope
        from ..services import accounts, vault

        def same_token(acc) -> bool:
            state = vault.decrypt_json(acc.session_enc) or {}
            return any(c.get("name") == "auth_token" and c.get("value") == token for c in state.get("cookies") or [])

        with session_scope() as db:
            return accounts.mark_collect_expired(db, "x", f"采集时发现登录失效：{detail}", matches=same_token)
    except Exception:  # noqa: BLE001
        logger.warning("could not mark the X collect account expired", exc_info=True)
        return 0
