"""「添加订阅」对话框用的：粘一个网址 → 识别出能订的源 + 最近几条预览；rss 添加前先校验。

识别本身复用 webpages/discovery.py（<link rel=alternate>、常见路径、站点适配器、内网地址拦截），
这里只多做两件事：GitHub 仓库地址直接给 releases / commits 的 Atom；没写 http(s):// 的补上。
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

import feedparser

from .webpages import PageFetchError
from .webpages.network import fetch_document

NOT_A_FEED = "不是有效的 RSS/Atom 订阅"

# github.com/<owner>/<repo> 后面可以带任何东西（/tree/main、/releases……）。
_GITHUB_REPO = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:/.*)?$")
_GITHUB_RESERVED = {"orgs", "settings", "topics", "explore", "marketplace", "sponsors", "features", "about", "login", "search", "trending"}


def normalize(url: str) -> str:
    url = url.strip()
    if url and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "https://" + url.lstrip("/")
    return url


def github_repo(url: str) -> tuple[str, str] | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in {"github.com", "www.github.com"}:
        return None
    m = _GITHUB_REPO.match(parts.path or "")
    if not m or m.group(1).lower() in _GITHUB_RESERVED:
        return None
    return m.group(1), m.group(2).removesuffix(".git")


def _github(owner: str, repo: str) -> dict:
    from .webpages.discovery import _feed

    candidates = []
    for path, label in (("releases.atom", "版本发布"), ("commits.atom", "提交记录")):
        url = f"https://github.com/{owner}/{repo}/{path}"
        try:
            found = _feed(fetch_document(url, timeout=8))
        except PageFetchError:
            continue
        if found:
            found["title"] = f"{owner}/{repo} · {label}"
            found["site_url"] = f"https://github.com/{owner}/{repo}"
            candidates.append(found)
    if not candidates:
        raise PageFetchError("没有找到这个 GitHub 仓库，或仓库不公开")
    return {"candidates": candidates, "message": "GitHub 仓库：可以订阅版本发布或提交记录"}


def preview(url: str) -> dict:
    """{candidates: [{kind, external_id, title, site_url, icon, items}], message}。抓取失败抛 PageFetchError。"""
    from .webpages.discovery import discover

    url = normalize(url)
    repo = github_repo(url)
    if repo:
        return _github(*repo)
    result = discover(url)
    for c in result["candidates"]:
        c.setdefault("icon", None)
        c.setdefault("items", [])
    return result


def check_rss(url: str) -> None:
    """添加 rss 前抓一次。能确定「不是订阅」（网页不存在、拿到的不是 RSS/Atom、内网地址）时抛 PageFetchError；
    暂时连不上、被限流、要登录这类没法判断的放行，交给采集器去报错和重试。"""
    try:
        document = fetch_document(url, timeout=10)
    except PageFetchError as exc:
        if exc.retryable or exc.render:
            return
        raise PageFetchError(f"{NOT_A_FEED}：{exc}") from exc
    if not feedparser.parse(document.body).version:
        raise PageFetchError(f"{NOT_A_FEED}。这是一个网页，可以粘贴到「添加」里自动识别它的订阅地址")
