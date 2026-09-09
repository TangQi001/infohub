"""X / Twitter collector, via a configurable bridge.

X has no free feed of its own, and as of 2026 there is no working public bridge
either -- measured from a proxied host: every surviving Nitter instance answers
403/429/502, twiiit 403s, and rsshub.app's twitter route is 404. So this
collector deliberately has no built-in endpoint. You point it at whatever bridge
you actually have, via the `twitter_bridge` setting:

    self-hosted RSSHub   https://rsshub.example.com/twitter/user/{handle}
    self-hosted Nitter   https://nitter.example.com/{handle}/rss
    a paid provider      https://provider.example/feed?user={handle}

`{handle}` is substituted with the account name. With the setting empty, feeds of
this kind fail with a clear message rather than silently returning nothing --
better an obvious error than a source you believe is working.
"""
from __future__ import annotations

from ..models import Feed
from .rss import RssCollector


class BridgeNotConfigured(RuntimeError):
    pass


class TwitterCollector(RssCollector):
    """Resolves a handle to a bridge URL, then parses it as an ordinary feed."""

    kind = "twitter"

    # The bridge does not serve a cached file: it logs into x.com and
    # scrapes the timeline while we wait. Measured at 44-46s per account
    # through the proxy, so anything near the 20s default fails on every
    # single feed while the bridge is in fact returning 200.
    timeout: float = 120.0

    def __init__(self, bridge_template: str = "") -> None:
        self.bridge_template = (bridge_template or "").strip()

    def fetch(self, feed: Feed):
        if not self.bridge_template:
            raise BridgeNotConfigured(
                "未配置 X 桥接地址：请在「设置 → 抓取 → X (Twitter) 桥接地址」中填写，"
                "例如自建 RSSHub 的 https://your-rsshub/twitter/user/{handle}"
            )
        if "{handle}" not in self.bridge_template:
            raise BridgeNotConfigured("桥接地址必须包含 {handle} 占位符")

        handle = feed.external_id.lstrip("@").strip()
        if not handle:
            raise ValueError("empty handle")

        url = self.bridge_template.replace("{handle}", handle)

        # Reuse the RSS parser against the resolved URL. A shallow copy keeps the
        # real feed row untouched -- external_id must stay the handle.
        proxy = Feed(
            id=feed.id,
            kind=feed.kind,
            external_id=url,
            title=feed.title,
            site_url=feed.site_url or f"https://x.com/{handle}",
        )
        drafts = super().fetch(proxy)

        # RssCollector may have rewritten the proxy's title/site_url from the
        # bridge's own metadata; carry over only what is useful.
        if not feed.site_url:
            feed.site_url = f"https://x.com/{handle}"
        return drafts
