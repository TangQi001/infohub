"""小红书热榜 —— via the THIRD-PARTY public API 60s.viki.moe.

!!! THIRD-PARTY SOURCE. MAY BREAK OR DISAPPEAR WITHOUT NOTICE. !!!

Xiaohongshu has no compliant anonymous hot-list endpoint (probed 2026-09-28).
The only working anonymous source is the community-run open-source API
https://60s.viki.moe/v2/rednote (project: github.com/vikiboss/60s), which
returns ~20 items in ~1.5 s. We call only its public URL -- none of its
internal headers, sessions or upstream tricks are copied here.

Because it is a third party:
* the feed is an ordinary feed that can be switched off in the sidebar;
* any failure (non-200 ``code``, empty ``data``, bad JSON) raises a plain
  RuntimeError, so it is COUNTED (error_count / last_error shown in the UI) and
  the downstream trend-workflows run marks itself "partial" -- never silent;
* no proxy (it is reached directly, like the other domestic sources).

The feed's external_id is informational (use ``hot``).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from ..models import Feed
from .base import USER_AGENT, Collector, EntryDraft

API_URL = "https://60s.viki.moe/v2/rednote"
CN = ZoneInfo("Asia/Shanghai")


class XhsHot60sCollector(Collector):
    kind = "xhs_hot_60s"

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        with httpx.Client(
            timeout=self.timeout,
            follow_redirects=True,
            proxy=None,
            trust_env=False,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        ) as client:
            resp = client.get(API_URL)
            if resp.status_code == 429 and "1027" in resp.text:
                # Measured 2026-09-28: Cloudflare "error code: 1027" = the site's own
                # Workers quota is used up -- down for everyone, not an IP ban on us.
                # Still a counted failure, just with a readable reason.
                raise RuntimeError("第三方 60s 接口被 Cloudflare 限流（error 1027：对方当日配额用尽，与本机无关）")
            resp.raise_for_status()
        try:
            payload = resp.json()
        except ValueError as exc:
            raise RuntimeError(f"第三方 60s 接口返回的不是 JSON：{resp.text[:120]!r}") from exc
        if payload.get("code") != 200:
            raise RuntimeError(f"第三方 60s 接口 code={payload.get('code')!r}：{str(payload.get('message'))[:120]}")
        items = payload.get("data")
        if not isinstance(items, list) or not items:
            raise RuntimeError("第三方 60s 接口 data 为空（接口可能已变更或下线）")

        if not feed.site_url:
            feed.site_url = "https://www.xiaohongshu.com/explore"

        now = datetime.now(timezone.utc)
        bucket = now.astimezone(CN).date().isoformat()
        drafts: list[EntryDraft] = []
        for index, item in enumerate(items, start=1):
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
            meta.append("来源 第三方 60s.viki.moe")
            text = f"{title}\n\n" + " · ".join(meta)
            html = f"<p>{title}</p><p><small>{' · '.join(meta)}</small></p>"
            if link:
                html += f'<p><a href="{link}">小红书搜索</a></p>'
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
