"""X / Twitter 账号时间线（2026-10-10 起不再经 RSSHub）。

默认直接调 X 网页版接口（collectors/xweb.py，和需求雷达的 X 搜索共用一个账号的 auth_token）：
UserByScreenName 把账号名换成 id（记在 feed.cursor 里，下一轮不用再换），UserTweets 拉最新一页。

没配 auth_token、又填了「X 桥接地址」（twitter_bridge）的，还按老办法走桥接：自建 RSSHub、Nitter
或付费服务都行，`{handle}` 换成账号名，按普通 RSS 解析。两样都没配就报错，绝不静默返回 0 条。

条目的 external_id 沿用 RSSHub 的写法（https://twitter.com/<账号>/status/<id>），
从桥接切到直连不会把同一条推再收一遍。
"""
from __future__ import annotations

import asyncio
import html

from ..models import Feed
from .base import EntryDraft, TransientFetchError
from .rss import RssCollector
from .xweb import XWeb, clean, walk_tweets

TIMEOUT = 90.0


class BridgeNotConfigured(RuntimeError):
    pass


class TwitterCollector(RssCollector):
    kind = "twitter"
    pace_seconds = 4.0
    # 桥接不是现成文件：它现登 x.com 去抓，经代理实测每个账号 44~46 秒。
    timeout: float = 120.0

    def __init__(self, bridge_template: str = "", *, auth_token: str = "", data_dir: str = "/data") -> None:
        self.bridge_template = (bridge_template or "").strip()
        self.auth_token = (auth_token or "").strip()
        self.data_dir = data_dir
        self.walled: str | None = None

    def fetch(self, feed: Feed):
        handle = feed.external_id.lstrip("@").strip()
        if not handle:
            raise ValueError("empty handle")
        if not feed.site_url:
            feed.site_url = f"https://x.com/{handle}"
        if self.auth_token:
            return self._direct(feed, handle)
        return self._bridge(feed, handle)

    # ------------------------------------------------------------ 直连
    def _direct(self, feed: Feed, handle: str) -> list[EntryDraft]:
        if self.walled:
            raise TransientFetchError(f"本轮已停：{self.walled}")
        try:
            return asyncio.run(asyncio.wait_for(self._timeline(feed, handle), TIMEOUT))
        except TransientFetchError as exc:
            if "限流" in str(exc) or "拒绝" in str(exc):
                self.walled = str(exc)  # 同一个账号，下一个也会碰壁
            raise
        except asyncio.TimeoutError as exc:
            self.walled = f"{int(TIMEOUT)} 秒没返回，多半被限流"
            raise TransientFetchError(self.walled) from exc

    async def _timeline(self, feed: Feed, handle: str) -> list[EntryDraft]:
        async with XWeb(self.auth_token, self.data_dir) as x:
            uid = (feed.cursor or "").removeprefix("uid:") if (feed.cursor or "").startswith("uid:") else ""
            if not uid:
                data = await x.gql("UserByScreenName", {"screen_name": handle, "withGrokTranslatedBio": False})
                res = ((data.get("data") or {}).get("user") or {}).get("result") or {}
                uid = res.get("rest_id") or ""
                if not uid:
                    raise TransientFetchError(f"X 上找不到账号 @{handle}（改名、注销或被封了）")
                feed.cursor = f"uid:{uid}"
            data = await x.gql("UserTweets", {
                "userId": uid, "count": 20, "includePromotedContent": False,
                "withQuickPromoteEligibilityTweetFields": False, "withVoice": True,
            })
        res = ((data.get("data") or {}).get("user") or {}).get("result") or {}
        if res.get("__typename") == "UserUnavailable":
            # 不是接口改版：X 不给看这个号的时间线（被封、设了保护或注销）。按普通失败算，连错多了自动停用。
            raise ValueError(f"X 不给看 @{handle} 的时间线（账号被封、设了保护或已注销）")
        try:
            tl = data["data"]["user"]["result"]["timeline"]
            instructions = (tl.get("timeline") or tl.get("timeline_v2") or {})["instructions"]
        except (KeyError, TypeError):
            raise TransientFetchError("X 时间线返回了认不出的结构（接口可能又改版了）") from None
        tweets, _ = walk_tweets(instructions)
        drafts = []
        for tw in tweets:
            text = clean(tw.text, 10000)
            title = f"RT {tw.rt_author}: {text}" if tw.retweet else text
            body = html.escape(tw.text or "").replace("\n", "<br>")
            for link in tw.links:
                body += f'<br><a href="{html.escape(link)}">{html.escape(link)}</a>'
            for img in tw.media:
                body += f'<br><img src="{html.escape(img)}">'
            d = EntryDraft(
                external_id=f"https://twitter.com/{handle}/status/{tw.id}",
                title=clean(title, 300),
                url=f"https://x.com/{handle}/status/{tw.id}",
                author=tw.author_name or handle,
                content_html=body,
                content_text=text,
            )
            if tw.at:
                d.published_at = tw.at
            drafts.append(d)
        return drafts

    # ------------------------------------------------------------ 桥接（老办法）
    def _bridge(self, feed: Feed, handle: str):
        if not self.bridge_template:
            raise BridgeNotConfigured(
                "X 账号没法抓：在「设置 → 需求雷达」填 X 账号的 auth_token（推荐，直连），"
                "或者在「设置 → 抓取」填一个桥接地址（自建 RSSHub / Nitter，含 {handle}）"
            )
        if "{handle}" not in self.bridge_template:
            raise BridgeNotConfigured("桥接地址必须包含 {handle} 占位符")
        url = self.bridge_template.replace("{handle}", handle)
        # 浅拷贝一份当 RSS 源解析：真的 feed 行上 external_id 必须还是账号名。
        proxy = Feed(id=feed.id, kind=feed.kind, external_id=url, title=feed.title, site_url=feed.site_url)
        return super().fetch(proxy)
