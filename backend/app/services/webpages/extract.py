"""Readable HTML and text from adapters, semantic markup or scored DOM blocks."""
from __future__ import annotations

import json
import re
from html import escape
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from . import Article, Document, PageFetchError
from .adapters import adapter_for

REMOVE = "script,style,noscript,nav,footer,aside,form,button,input,iframe,object,embed,svg,canvas,template,[hidden],[aria-hidden='true'],.comments,#comments,.cookie-banner,.newsletter-signup,.share-buttons,.related-posts"
ALLOWED = {"p", "div", "section", "article", "main", "span", "h1", "h2", "h3", "h4", "h5", "h6", "a", "img", "picture", "source", "pre", "code", "blockquote", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td", "strong", "em", "b", "i", "u", "s", "del", "br", "hr", "figure", "figcaption", "sup", "sub", "details", "summary", "math", "annotation"}
ATTRS = {"a": {"href", "title"}, "img": {"src", "alt", "title", "width", "height"}, "source": {"srcset", "type"}, "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan"}, "ol": {"start"}, "code": {"class"}, "math": {"xmlns"}}
GENERIC = ("[itemprop='articleBody']", ".entry-content", ".post-content", ".article-content", ".article-body", ".post-body", ".blog-content", ".prose", "article", "main", "[role='main']")


def _text(node: Tag) -> str:
    parts = []
    for block in node.find_all(["p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "li", "blockquote", "tr", "figcaption"]):
        if block.find_parent(["pre", "li", "blockquote", "tr"]) is not None:
            continue
        value = block.get_text("\n" if block.name == "pre" else " ", strip=True)
        if value:
            parts.append(value)
    return "\n\n".join(parts) if parts else node.get_text("\n", strip=True)


def clean_html(html: str, url: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    for node in list(soup.select(REMOVE)):
        node.decompose()
    for node in list(soup.find_all(True)):
        if node.name not in ALLOWED:
            node.unwrap()
            continue
        if node.name == "img":
            node["src"] = node.get("data-src") or node.get("data-original") or node.get("src") or ""
        node.attrs = {k: v for k, v in node.attrs.items() if k in ATTRS.get(node.name, set())}
        for attr in ("href", "src"):
            if node.get(attr):
                absolute = urljoin(url, str(node[attr]))
                if urlsplit(absolute).scheme in {"http", "https", "mailto"}:
                    node[attr] = absolute
                else:
                    del node[attr]
    return str(soup).strip(), _text(soup)


def _score(node: Tag) -> float:
    text = node.get_text(" ", strip=True)
    linked = sum(len(a.get_text(" ", strip=True)) for a in node.find_all("a"))
    density = linked / max(1, len(text))
    return len(text) * (1 - density) ** 2 + min(len(node.find_all("p")), 30) * 40


def _json_articles(value):
    if isinstance(value, list):
        for item in value:
            yield from _json_articles(item)
    elif isinstance(value, dict):
        if isinstance(value.get("articleBody"), str):
            yield value
        yield from _json_articles(value.get("@graph"))


def extract_article(document: Document, *, method: str = "http") -> Article:
    if "text/plain" in document.content_type or "text/markdown" in document.content_type:
        text = document.body.strip()
        if len(text) < 120:
            raise PageFetchError("网页文本太短，无法确认正文", render=True)
        return Article(document.url, "", f"<pre>{escape(text)}</pre>", text, "text", method)
    soup = BeautifulSoup(document.body, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    login_form = soup.select_one('input[type="password"]') is not None
    if re.search(r"^(just a moment|access denied|attention required|verify you are human|robot check)", title, re.I) or soup.select_one("#challenge-running,#cf-challenge-running,.g-recaptcha"):
        raise PageFetchError("网站显示人机验证，未取得正文", render=True)
    schema = []
    for node in soup.select('script[type="application/ld+json"]'):
        try:
            schema.extend(_json_articles(json.loads(node.string or node.get_text())))
        except (ValueError, TypeError):
            continue
    adapter = adapter_for(document.url)
    for node in list(soup.select(REMOVE + ("," + ",".join(adapter.remove) if adapter and adapter.remove else ""))):
        node.decompose()
    selectors = ((adapter.selectors if adapter else ()) + GENERIC)
    best = None
    for selector in selectors:
        candidates = [node for node in soup.select(selector) if len(node.get_text(" ", strip=True)) >= 120]
        if candidates:
            best = max(candidates, key=_score)
            # Short teaser <article>s should not hide a much longer main body.
            if len(best.get_text(" ", strip=True)) >= 400:
                break
    if best is None:
        candidates = [node for node in soup.select("div,section,body") if len(node.get_text(" ", strip=True)) >= 120]
        best = max(candidates, key=_score, default=None)
    html, text = clean_html(str(best), document.url) if best else ("", "")
    if schema:
        item = max(schema, key=lambda item: len(item["articleBody"]))
        body = item["articleBody"].strip()
        if len(body) > len(text) * 1.25:
            html, text = clean_html(body, document.url) if "<p" in body else ("".join(f"<p>{escape(p)}</p>" for p in body.splitlines() if p.strip()), body)
            title = str(item.get("headline") or title)
    if len(text) < 120:
        raise PageFetchError("网页没有可提取的正文，可能需要 JavaScript 渲染或登录", render=True)
    if len(text) < 1500 and login_form:
        raise PageFetchError("此网页需要登录后才能读取正文")
    return Article(document.url, title, html, text, adapter.name if adapter else "generic", method)
