"""小红书热榜 —— via the THIRD-PARTY public API 60s.viki.moe.

!!! THIRD-PARTY SOURCE. MAY BREAK OR DISAPPEAR WITHOUT NOTICE. !!!

Xiaohongshu has no compliant anonymous hot-list endpoint (probed 2026-09-28).
Uses the community-run API https://60s.viki.moe/v2/rednote and a public
instance listed by that project at https://docs.60s-api.viki.moe/7306811m0.
Only public URLs are called; no credentials are sent to these instances.

Because it is a third party:
* the feed is an ordinary feed that can be switched off in the sidebar;
* malformed responses try the next instance and are never treated as success;
* network failures, rate limits and server errors remain visible but do not
  disable the feed; the next scheduled pass retries automatically;
* the configured proxy is respected, including on hosts using fake-IP DNS.

The feed's external_id is informational (use ``hot``).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
import logging
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from ..models import Feed
from .base import Collector, EntryDraft, TransientFetchError, http_client

API_URL = "https://60s.viki.moe/v2/rednote"
FALLBACK_API_URLS = ("https://60s.mizhoubaobei.top/v2/rednote",)
CN = ZoneInfo("Asia/Shanghai")
logger = logging.getLogger(__name__)


class XhsHot60sCollector(Collector):
    kind = "xhs_hot_60s"

    # The upstream list in the module docstring says "primary, then fallback",
    # but which instance is healthy rotates: measured 2026-11-01, the primary
    # answered code=500 on every request while the fallback answered 200 on
    # 15/15. Trying the dead one first cost a wasted round trip every pass, so
    # the order now follows whatever worked last (per process, which is enough
    # -- a pass is one process and the rotation is not faster than that).
    _last_good: str | None = None

    def _candidates(self) -> tuple[str, ...]:
        urls = (API_URL, *FALLBACK_API_URLS)
        if self._last_good in urls:
            return (self._last_good, *(u for u in urls if u != self._last_good))
        return urls

    def _fetch_items(self) -> tuple[list[dict], str]:
        errors: list[str] = []
        temporary = False
        for url in self._candidates():
            host = urlparse(url).netloc
            try:
                with http_client(self.timeout, url=url) as client:
                    resp = client.get(url, headers={"Accept": "application/json"})
                    if resp.status_code == 429 or resp.status_code >= 500:
                        raise TransientFetchError(f"HTTP {resp.status_code}")
                    resp.raise_for_status()
                    payload = resp.json()
                if not isinstance(payload, dict):
                    raise ValueError("响应不是对象")
                # The 60s API reports upstream trouble *inside* a 200: `code`
                # carries the real verdict and `data` is null. Treat any
                # non-200 code as an instance-level failure so the next
                # candidate is tried, rather than as a dead feed.
                if payload.get("code") != 200:
                    if payload.get("code") in (429, 500, 502, 503, 504):
                        raise TransientFetchError(f"code={payload.get('code')}")
                    raise ValueError(f"code={payload.get('code')!r}")
                items = payload.get("data")
                if not isinstance(items, list) or not any(isinstance(item, dict) and str(item.get("title") or "").strip() for item in items):
                    raise ValueError("热榜为空或缺少标题")
                if errors:
                    logger.warning("小红书热榜切换至备用实例 %s：%s", host, "; ".join(errors))
                if self._last_good != url:
                    logger.info("小红书热榜本轮实例切到 %s", host)
                    self._last_good = url
                return items, host
            except (httpx.HTTPError, ValueError, TransientFetchError) as exc:
                if isinstance(exc, (httpx.RequestError, TransientFetchError)):
                    temporary = True
                errors.append(f"{host}: {type(exc).__name__}: {exc}")
        message = "小红书第三方热榜不可用：" + "; ".join(errors)
        if temporary:
            raise TransientFetchError(message + "；下一轮自动重试")
        raise RuntimeError(message)

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        items, source = self._fetch_items()

        if not feed.site_url:
            feed.site_url = "https://www.xiaohongshu.com/explore"

        now = datetime.now(timezone.utc)
        bucket = now.astimezone(CN).date().isoformat()
        drafts: list[EntryDraft] = []
        for index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            rank = int(item.get("rank") or index)
            score = str(item.get("score") or "").strip()
            word_type = str(item.get("word_type") or "").strip()
            link = str(item.get("link") or "").strip() or None
            meta = [f"排名 {rank}"]
            if score:
                meta.append(f"热度 {score}")
            if word_type:
                meta.append(f"标记 {word_type}")
            meta.append(f"来源 第三方 {source}")
            text = f"{title}\n\n" + " · ".join(meta)
            html = f"<p>{escape(title)}</p><p><small>{escape(' · '.join(meta))}</small></p>"
            if link:
                html += f'<p><a href="{escape(link, quote=True)}">小红书搜索</a></p>'
            drafts.append(
                EntryDraft(
                    # The API exposes no stable id; the title is the topic.
                    external_id=f"{title[:200]}@{bucket}",
                    title=f"#{rank} {title}",
                    url=link,
                    author="小红书热榜（第三方）",
                    content_html=html,
                    content_text=text,
                    published_at=now - timedelta(seconds=rank),
                )
            )
        if not drafts:
            raise RuntimeError("第三方 60s 接口的条目都缺标题（字段变了？）")
        return drafts
