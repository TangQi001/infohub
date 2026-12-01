"""抖音热榜（网页版热搜榜）collector.

Anonymous endpoint, measured 2026-09-28 from this host:

    GET https://www.douyin.com/aweme/v1/web/hot/search/list/
        ?device_platform=webapp&aid=6383&channel=channel_pc_web&detail_list=1

Two things that are easy to get wrong:

* Without a browser User-Agent *and* ``Referer: https://www.douyin.com/`` it
  answers **HTTP 200 with an empty body**. So "200" means nothing here: an empty
  body or a missing ``data.word_list`` is treated as a real (counted) failure,
  never as "no new items".
* Use the configured HTTP proxy when present. In a fake-IP DNS deployment,
  containers cannot connect directly to the synthetic address returned by DNS;
  the proxy resolves and routes the original hostname.

No cookies, no login. Keyword search needs a login and is deliberately not
implemented. The feed's external_id is informational (use ``hot``).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from zoneinfo import ZoneInfo

import httpx

from ..models import Feed
from .base import Collector, EntryDraft, TransientFetchError, http_client

HOT_URL = "https://www.douyin.com/aweme/v1/web/hot/search/list/"
PARAMS = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "detail_list": "1",
}
# The list is a Chinese daily chart; bucket by the Chinese calendar day.
CN = ZoneInfo("Asia/Shanghai")


class DouyinHotCollector(Collector):
    kind = "douyin_hot"

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        try:
            with http_client(self.timeout, url=HOT_URL) as client:
                resp = client.get(HOT_URL, params=PARAMS, headers={
                    "Referer": "https://www.douyin.com/",
                    "Accept": "application/json, text/plain, */*",
                })
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise TransientFetchError(f"抖音热榜 HTTP {resp.status_code}，下一轮自动重试")
                resp.raise_for_status()
                body = resp.text.strip()
        except httpx.RequestError as exc:
            raise TransientFetchError(f"抖音热榜连接失败（{type(exc).__name__}），下一轮自动重试") from exc

        if not body:
            raise RuntimeError("抖音热榜返回空响应（HTTP 200 但无内容，多半是请求头被拒）")
        try:
            data = resp.json()
        except ValueError as exc:
            raise RuntimeError(f"抖音热榜返回的不是 JSON：{body[:120]!r}") from exc
        words = ((data or {}).get("data") or {}).get("word_list")
        if not isinstance(words, list) or not words:
            raise RuntimeError(f"抖音热榜缺少 data.word_list（status_code={data.get('status_code')!r}）")

        if not feed.site_url:
            feed.site_url = "https://www.douyin.com/hot"

        now = datetime.now(timezone.utc)
        bucket = now.astimezone(CN).date().isoformat()
        drafts: list[EntryDraft] = []
        for index, item in enumerate(words, start=1):
            word = str(item.get("word") or "").strip()
            sentence_id = str(item.get("sentence_id") or "").strip()
            if not word or not sentence_id:
                continue
            position = int(item.get("position") or index)
            hot_value = item.get("hot_value")
            video_count = item.get("video_count")
            tag = item.get("sentence_tag")
            event_time = item.get("event_time")
            started = ""
            if isinstance(event_time, (int, float)) and event_time > 0:
                started = datetime.fromtimestamp(event_time, CN).strftime("%Y-%m-%d %H:%M")

            meta = [f"排名 {position}"]
            if hot_value is not None:
                meta.append(f"热度 {hot_value}")
            if video_count is not None:
                meta.append(f"相关视频 {video_count}")
            if tag not in (None, "", 0):
                meta.append(f"分类标签 {tag}")
            if started:
                meta.append(f"上榜 {started}")
            text = f"{word}\n\n" + " · ".join(meta)
            url = f"https://www.douyin.com/hot/{sentence_id}"
            html = f"<p>{escape(word)}</p><p><small>{escape(' · '.join(meta))}</small></p><p><a href=\"{url}\">{url}</a></p>"
            drafts.append(
                EntryDraft(
                    external_id=f"{sentence_id}@{bucket}",
                    title=f"#{position} {word}",
                    url=url,
                    author="抖音热榜",
                    content_html=html,
                    content_text=text,
                    # Same trick as GitHub Trending: offset by rank so the
                    # newest-first timeline keeps #1 on top.
                    published_at=now - timedelta(seconds=position),
                )
            )
        if not drafts:
            raise RuntimeError("抖音热榜 word_list 里没有可用条目（字段变了？）")
        return drafts
