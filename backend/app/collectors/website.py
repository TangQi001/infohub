"""Bounded, one-level website subscriptions for sites without RSS."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from ..models import Feed
from ..services.webpages import PageFetchError
from ..services.webpages.adapters import adapter_for
from ..services.webpages.extract import extract_article
from ..services.webpages.network import fetch_document, validate_url
from .base import Collector, EntryDraft, TransientFetchError


class WebsiteCollector(Collector):
    kind = "website"

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        try:
            document = fetch_document(feed.external_id)
        except PageFetchError as exc:
            if exc.retryable:
                raise TransientFetchError(str(exc)) from exc
            if exc.render:
                # The article queue can render this page in the browser service.
                return [EntryDraft(external_id=feed.external_id, title=feed.title, url=feed.external_id)]
            raise
        feed.site_url = document.url
        soup = BeautifulSoup(document.body, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else feed.title
        if feed.title.startswith("http"):
            feed.title = title[:300]
        adapter = adapter_for(document.url)
        # A detail page should not turn its related-article links into a feed.
        is_article = bool(soup.select_one('meta[property="og:type"][content="article"], [itemtype$="BlogPosting"]'))
        selectors = (adapter.links if adapter else ()) + ("article h2 a[href]", "article h3 a[href]", "main h2 a[href]", "main h3 a[href]", ".post-list a[href]", ".blog-list a[href]")
        links = {}
        if not is_article:
            for selector in selectors:
                for anchor in soup.select(selector):
                    url = urljoin(document.url, anchor.get("href") or "").split("#")[0]
                    label = anchor.get_text(" ", strip=True)
                    if not label or len(label) < 8 or url.rstrip("/") == document.url.rstrip("/") or urlsplit(url).hostname != urlsplit(document.url).hostname:
                        continue
                    if re.search(r"\.(xml|json|png|jpg|jpeg|svg|gif|pdf|zip)(?:\?|$)", url, re.I):
                        continue
                    try:
                        validate_url(url, resolve=False)
                    except PageFetchError:
                        continue
                    links.setdefault(url, label[:600])
                if len(links) >= 30:
                    break
        if len(links) >= 2:
            return [EntryDraft(external_id=url, title=label, url=url) for url, label in list(links.items())[:30]]
        try:
            article = extract_article(document)
            digest = hashlib.sha256((document.url + "\n" + article.text).encode()).hexdigest()
            return [EntryDraft(external_id=digest, title=article.title or title, url=document.url,
                               content_html=article.html, content_text=article.text)]
        except PageFetchError as exc:
            if not exc.render:
                raise
            return [EntryDraft(external_id=document.url, title=title, url=document.url)]
