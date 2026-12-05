"""订阅源目录：「RSS 订阅 → 搜索订阅源」和 AI 助手查找订阅源用的（2026-12-03）。

数据是 scripts/build_feed_catalog.py 从 GitHub 上的公开列表拼出来的一个压缩 JSON
（RSSHub 路由——Folo 用的就是这一套、中文独立博客、awesome-rss-feeds、工程博客、HN 个人博客，外加一份精选），
随镜像发布，请求时不联网。八千来条，整份读进内存，搜索就是逐条打分，几毫秒的事。

两种条目：
* feed：直接是一个 RSS / Atom 地址。
* rsshub：RSSHub 路由模板，例如 `/github/trending/:since/:language?`。订阅时拼到设置里的
  RSSHub 实例地址后面；带必填参数的要先填参数（resolve_route）。
"""
from __future__ import annotations

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

PATH = Path(__file__).resolve().parent.parent / "data" / "feed_catalog.json.gz"
DEFAULT_RSSHUB = "https://rsshub.rssforever.com"

# 页面上的快捷标签：按这个顺序显示，后面再跟数量最多的其他标签。
FEATURED_TAGS = ("精选", "AI", "科技", "编程", "中文", "个人博客", "新媒体", "社交媒体", "论文", "财经", "设计", "游戏")


@lru_cache(maxsize=1)
def entries() -> tuple[dict, ...]:
    try:
        data = json.loads(gzip.decompress(PATH.read_bytes()))
    except FileNotFoundError:
        return ()
    out = []
    for e in data.get("entries", []):
        e["_hay"] = " ".join([
            e.get("title", ""), e.get("site", ""), e.get("url", ""), e.get("route", ""),
            " ".join(e.get("tags", [])), e.get("description", ""), e.get("source", ""),
        ]).lower()
        e["_title"] = e.get("title", "").lower()
        out.append(e)
    return tuple(out)


@lru_cache(maxsize=1)
def by_id() -> dict[str, dict]:
    return {e["id"]: e for e in entries()}


def _norm_url(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", (url or "").strip()).rstrip("/").lower()


def _tokens(q: str) -> list[str]:
    q = q.strip().lower()
    if not q:
        return []
    return [t for t in re.split(r"[\s,，、/]+", q) if t]


def _hit(token: str, text: str) -> bool:
    # 短的英文词（ai、ml、go）按整词匹配，免得「ai」命中 email、aicaijing。
    if token.isascii() and len(token) <= 3:
        return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text) is not None
    return token in text


def _score(e: dict, tokens: list[str], whole: str) -> float:
    title, hay = e["_title"], e["_hay"]
    tags = {t.lower() for t in e.get("tags", [])}
    score = 0.0
    if whole and title == whole:
        score += 100
    elif whole and title.startswith(whole):
        score += 60
    elif whole and whole in title:
        score += 40
    for t in tokens:
        if t in tags:
            score += 14
        if _hit(t, title):
            score += 12
        elif _hit(t, hay):
            score += 4
        elif t not in tags:
            return 0.0  # 每个词都要出现
    if e.get("featured"):
        score += 15
    if e.get("type") == "rsshub":
        if e.get("needs_config"):
            score -= 8
        if e.get("required"):
            score -= 6  # 要先填参数才能订
    return score


def resolve_route(route: str, params: dict[str, str] | None = None) -> str:
    """把路由模板和参数拼成一条具体路径。必填参数缺了就抛 ValueError。"""
    params = {k: str(v).strip() for k, v in (params or {}).items() if str(v or "").strip()}
    out: list[str] = []
    for seg in route.strip("/").split("/"):
        m = re.fullmatch(r":(\w+)(\{[^}]*\})?(\?)?", seg)
        if not m:
            out.append(seg)
            continue
        name, _pattern, optional = m.groups()
        value = params.get(name)
        if value is None:
            if optional:
                # 可选参数缺了：后面的参数也都只能缺（RSSHub 路由的可选段都在末尾）。
                break
            raise ValueError(f"缺少参数 {name}")
        out.append(quote(value, safe="/"))
    return "/" + "/".join(out)


def feed_url(e: dict, base: str, params: dict[str, str] | None = None) -> str | None:
    """条目的订阅地址。rsshub 条目：给了参数用参数；没有必填参数就直接拼；有必填参数又没给，返回 None
    （示例路径里是别人的用户名、别人的分类，不能当成用户要订的东西）。"""
    if e.get("type") == "feed":
        return e.get("url")
    base = (base or DEFAULT_RSSHUB).rstrip("/")
    if params or not e.get("required"):
        return base + resolve_route(e["route"], params or {})
    return None


def public(e: dict, base: str, subscribed: set[str]) -> dict:
    url = feed_url(e, base)
    out = {k: v for k, v in e.items() if not k.startswith("_")}
    out["feed_url"] = url
    if e.get("type") == "rsshub" and e.get("example"):
        out["example_url"] = (base or DEFAULT_RSSHUB).rstrip("/") + e["example"]
    out["subscribed"] = bool(url and _norm_url(url) in subscribed)
    # RSSHub 路由要实例配 cookie / key 才能用（公共实例多半不行）：界面上标出来。直接 RSS 恒为 False。
    out["needs_config"] = bool(e.get("needs_config"))
    return out


def search(
    q: str = "", *, tag: str | None = None, lang: str | None = None, kind: str | None = None,
    limit: int = 30, offset: int = 0, base: str = DEFAULT_RSSHUB, subscribed: set[str] | None = None,
) -> dict:
    subscribed = subscribed or set()
    tokens = _tokens(q)
    whole = q.strip().lower()
    scored: list[tuple[float, int, dict]] = []
    for i, e in enumerate(entries()):
        if tag and tag not in e.get("tags", []):
            continue
        if lang and e.get("lang") != lang:
            continue
        if kind and e.get("type") != kind:
            continue
        if tokens:
            s = _score(e, tokens, whole)
            if s <= 0:
                continue
        else:
            # 没有关键词：精选在前，其余按原顺序。
            s = 10.0 if e.get("featured") else 0.0
        scored.append((s, -i, e))
    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    page = scored[offset: offset + limit]
    return {
        "total": len(scored),
        "items": [public(e, base, subscribed) for _, _, e in page],
    }


def tags(limit: int = 40) -> list[dict]:
    counts: dict[str, int] = {}
    for e in entries():
        for t in e.get("tags", []):
            counts[t] = counts.get(t, 0) + 1
    first = [{"tag": t, "count": counts[t]} for t in FEATURED_TAGS if t in counts]
    rest = sorted((t for t in counts if t not in FEATURED_TAGS), key=lambda t: -counts[t])
    return first + [{"tag": t, "count": counts[t]} for t in rest[: max(0, limit - len(first))]]


def stats() -> dict:
    sources: dict[str, int] = {}
    for e in entries():
        sources[e.get("source", "")] = sources.get(e.get("source", ""), 0) + 1
    return {"total": len(entries()), "sources": sources}


def subscribed_urls(urls: list[str]) -> set[str]:
    return {_norm_url(u) for u in urls if u}
