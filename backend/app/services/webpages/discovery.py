"""Accept a feed URL or discover RSS/Atom links from a normal website URL."""
from __future__ import annotations

import calendar
from datetime import datetime, timezone
from urllib.parse import urljoin

import feedparser
from bs4 import BeautifulSoup

from . import PageFetchError
from .adapters import adapter_for
from .network import fetch_document, validate_url


def _samples(parsed, limit: int = 5) -> list[dict]:
    """The newest few items, for the subscribe dialog's preview. Same parsing as the collector."""
    out = []
    for item in parsed.entries[:limit]:
        published = None
        for key in ("published_parsed", "updated_parsed", "created_parsed"):
            if item.get(key):
                try:
                    # feedparser 给的是 UTC 的 struct_time。
                    published = datetime.fromtimestamp(calendar.timegm(item[key]), tz=timezone.utc).isoformat()
                    break
                except (TypeError, ValueError, OverflowError):
                    continue
        out.append({"title": str(item.get("title") or "(无标题)")[:300], "url": item.get("link"), "published_at": published})
    return out


def _feed(document):
    parsed = feedparser.parse(document.body)
    if not parsed.version:
        return None
    image = parsed.feed.get("image") or {}
    icon = parsed.feed.get("icon") or (image.get("href") if isinstance(image, dict) else None)
    return {"kind": "rss", "external_id": document.url,
            "title": str(parsed.feed.get("title") or document.url)[:300],
            "site_url": str(parsed.feed.get("link") or document.url)[:1000],
            # Extra keys for /api/feeds/preview; /api/feeds/discover's response model drops them.
            "icon": str(icon)[:1000] if icon else None,
            "items": _samples(parsed)}


def discover(url: str) -> dict:
    try:
        document = fetch_document(url, timeout=12)
    except PageFetchError as exc:
        # Some homepages reject HTTP clients while their official RSS works.
        adapter = adapter_for(url)
        if exc.render and adapter:
            for path in adapter.feeds:
                try:
                    if found := _feed(fetch_document(urljoin(url, path), timeout=8)):
                        return {"candidates": [found], "message": "已识别网站提供的 RSS 订阅地址"}
                except PageFetchError:
                    continue
        if exc.render:
            normalized = validate_url(url)
            return {"candidates": [{"kind": "website", "external_id": normalized, "title": normalized, "site_url": normalized}],
                    "message": "网站限制普通请求，可添加为网页订阅并尝试浏览器读取；登录或验证限制会显示在文章中"}
        raise
    if candidate := _feed(document):
        return {"candidates": [candidate], "message": "已识别 RSS / Atom 订阅源"}
    soup = BeautifulSoup(document.body, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else document.url
    adapter = adapter_for(document.url)
    urls = []
    for node in soup.select('link[rel~="alternate"][href]'):
        if any(token in str(node.get("type", "")).lower() for token in ("rss", "atom", "feed+json")):
            urls.append(urljoin(document.url, node["href"]))
    if adapter:
        urls.extend(urljoin(document.url, path) for path in adapter.feeds)
    # Common conventions help sites which omit <link rel="alternate">.
    urls.extend(urljoin(document.url, path) for path in ("/feed", "/rss.xml", "/atom.xml"))
    candidates = []
    for candidate_url in list(dict.fromkeys(urls))[:6]:
        if len(candidates) >= 4:
            break
        try:
            found = _feed(fetch_document(candidate_url, timeout=6))
            if found and not any(c["external_id"] == found["external_id"] for c in candidates):
                candidates.append(found)
        except PageFetchError:
            continue
        if candidates and len(urls) > 5:
            break
    if candidates:
        return {"candidates": candidates, "message": "已找到网站的订阅地址，添加后自动补全文章正文"}
    return {"candidates": [{"kind": "website", "external_id": document.url,
                            "title": title[:300], "site_url": document.url}],
            "message": "未找到 RSS，将订阅这个网页；可识别的文章链接会自动收集，单页内容变化也会保存"}
