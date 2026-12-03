"""审美专栏：设计灵感站点，每天固定钟点抓一轮（2026-11-25）。

一个源 = 一个站点，external_id 是站点名：

- ``behance``  官方 RSS（Featured Projects）。behance.net 的网页对本机出口 403，RSS 是唯一稳定的入口；
  它不认分类参数（?field= 写什么都一样），所以拿到的是全站精选，UI、品牌、插画都有。
- ``awwwards`` 官方「Sites of the day」RSS，挂在 feedburner 上。awwwards.com 本站对本机出口整站 403，
  feedburner 那份是 Awwwards 自己生成的，每条带一张截图和一段介绍。
- ``dribbble`` 没有 RSS，网页先过一道人机校验，只有有头浏览器过得去 —— 所以它在 browser 容器里抓
  （modules/browser/design.py），worker 不碰。

「每天 8 点」不用 cron：和日报一样每隔几分钟看一眼「今天的钟点过了没、这个源今天抓过没」，
容器在 8 点那会儿正好重启也只是晚几分钟补上，不会漏一天，也不会一天抓两次。

每条的 content_html 都是「一张图 + 一段说明」：阅读器照常能读，审美墙从里面取第一张图，
后台翻译照常翻标题和说明，不需要给 entries 加列。
"""
from __future__ import annotations

import calendar
import html as html_lib
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..models import Feed
from ..services.design_images import cache_covers
from .base import Collector, EntryDraft, TransientFetchError, http_client

SITES: dict[str, dict[str, str]] = {
    "behance": {
        "title": "Behance 精选",
        "site_url": "https://www.behance.net/",
        "feed": "https://www.behance.net/feeds/projects",
    },
    "dribbble": {
        "title": "Dribbble 热门",
        "site_url": "https://dribbble.com/shots/popular",
    },
    "awwwards": {
        "title": "Awwwards 每日最佳网站",
        "site_url": "https://www.awwwards.com/websites/sites_of_the_day/",
        "feed": "https://feeds.feedburner.com/awwwards-sites-of-the-day",
    },
}

# 要开浏览器的站点：worker 跳过，browser 容器来抓。
BROWSER_SITES = {"dribbble"}

DEFAULT_TZ = "Europe/London"
DEFAULT_HOUR = 8

_IMG = re.compile(r"""<img\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.I)
_TAG = re.compile(r"<[^>]+>")


def site_of(feed: Feed) -> str:
    return (feed.external_id or "").strip().lower().split(":", 1)[0]


def browser_only(feed: Feed) -> bool:
    return site_of(feed) in BROWSER_SITES


def _tz(conf: dict) -> ZoneInfo:
    try:
        return ZoneInfo(str(conf.get("design_timezone") or DEFAULT_TZ))
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TZ)


def current_slot(conf: dict, now: datetime | None = None) -> datetime:
    """最近一次已经过去的「每天 N 点」，UTC。"""
    tz = _tz(conf)
    hour = min(max(int(conf.get("design_hour") or DEFAULT_HOUR), 0), 23)
    local = (now or datetime.now(timezone.utc)).astimezone(tz)
    slot = local.replace(hour=hour, minute=0, second=0, microsecond=0)
    if local < slot:
        slot -= timedelta(days=1)
    return slot.astimezone(timezone.utc)


def is_due(feed: Feed, conf: dict, now: datetime | None = None) -> bool:
    """新加的源马上抓一次；之后每过一个「每天 N 点」抓一次。"""
    last = feed.last_fetched_at
    if last is None:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return last < current_slot(conf, now)


def card_html(image: str | None, text: str, link: str | None = None) -> str:
    """一张图 + 一段说明，审美墙和阅读器都认这个结构。"""
    parts = []
    if image:
        parts.append(f'<p><img src="{html_lib.escape(image, quote=True)}" alt="" loading="lazy" /></p>')
    for para in [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]:
        parts.append(f"<p>{html_lib.escape(para)}</p>")
    if link:
        parts.append(f'<p><a href="{html_lib.escape(link, quote=True)}">查看原作</a></p>')
    return "\n".join(parts)


def _plain(fragment: str | None) -> str:
    text = _TAG.sub("\n", fragment or "")
    text = html_lib.unescape(text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    # 保留段落：连续空行并成一个。
    out, blank = [], False
    for line in lines:
        if line:
            out.append(line)
            blank = False
        elif not blank and out:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def _published(entry) -> datetime:
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                # feedparser 给的是 UTC 的 struct_time；mktime 会按容器本地时区解释，差出 8 小时。
                return datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)
            except (TypeError, ValueError, OverflowError):
                continue
    return datetime.now(timezone.utc)


def drafts_from_rss(site: str, body: bytes) -> list[EntryDraft]:
    import feedparser  # worker / api 镜像里有；browser 镜像不需要这条路径

    parsed = feedparser.parse(body)
    drafts: list[EntryDraft] = []
    for e in parsed.entries:
        link = e.get("link") or e.get("id")
        if not link:
            continue
        raw = (e.get("content") or [{}])[0].get("value") or e.get("summary") or e.get("description") or ""
        m = _IMG.search(raw)
        image = html_lib.unescape(m.group(1)) if m else None
        text = _plain(raw)
        title = html_lib.unescape(e.get("title") or "").strip()
        drafts.append(EntryDraft(
            external_id=f"{site}:{link}",
            title=title or link,
            url=link,
            author=e.get("author") or None,
            content_html=card_html(image, text),
            content_text=text or None,
            published_at=_published(e),
        ))
    return drafts


class DesignCollector(Collector):
    kind = "design"
    timeout = 30.0

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        site = site_of(feed)
        spec = SITES.get(site)
        if spec is None:
            raise ValueError(f"不认识的审美站点「{feed.external_id}」，可选：{', '.join(SITES)}")
        if site in BROWSER_SITES:
            # 走到这里只可能是手动「立即抓取」：worker 和 api 容器里没有浏览器。
            raise TransientFetchError(f"{spec['title']} 要用浏览器抓，由 browser 容器每天定时抓取")
        with http_client(self.timeout, spec["feed"]) as client:
            resp = client.get(spec["feed"])
        if resp.status_code in {403, 408, 425, 429} or resp.status_code >= 500:
            raise TransientFetchError(f"{spec['title']} 返回 HTTP {resp.status_code}")
        resp.raise_for_status()
        drafts = drafts_from_rss(site, resp.content)
        if not drafts:
            raise TransientFetchError(f"{spec['title']} 的 RSS 里没有条目")
        cache_covers(draft.content_html for draft in drafts)
        return drafts
