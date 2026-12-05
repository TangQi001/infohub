#!/usr/bin/env python3
"""Build the RSS source catalog behind 「RSS 订阅 → 搜索订阅源」 (2026-12-03).

Pulls public lists from GitHub, normalises them into one list and writes
backend/app/data/feed_catalog.json.gz. The api only reads that file; nothing
is fetched at request time. Rerun this script to refresh the catalog:

    python3 scripts/build_feed_catalog.py            # all sources
    python3 scripts/build_feed_catalog.py --verify   # also probe the curated list

Sources (all public, MIT/CC licensed lists):
  * RSSHub routes (what Folo builds on): DIYgod/RSSHub gh-pages build/routes.json.
    Stored as route templates; the api prefixes the configured RSSHub instance.
  * timqian/chinese-independent-blogs: Chinese independent blogs with feed URLs.
  * plenaryapp/awesome-rss-feeds: categorised + per-country OPML.
  * kilimchoi/engineering-blogs: company engineering blogs.
  * outcoldman/hackernews-personal-blogs: personal blogs popular on Hacker News.
  * CURATED below: AI / tech sources this InfoHub is mostly used for.

Standard library only, so it runs on the host without a virtualenv.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "backend" / "app" / "data" / "feed_catalog.json.gz"
RAW = "https://raw.githubusercontent.com"
UA = "InfoHub-catalog-builder/1.0"

AWESOME_RECOMMENDED = [
    "Android Development", "Android", "Animal & Wildlife", "Apple", "Architecture", "Beauty", "Books",
    "Business & Economy", "Cars", "Chess", "Cricket", "Cryptocurrency", "Cyber security", "DIY", "Environment",
    "Fashion", "Food", "Football", "Funny", "Gaming", "History", "Interior design", "Memes", "Movies", "Music",
    "Nature", "News", "Personal finance", "Photography", "Programming", "Science", "Space", "Sports", "Startups",
    "Tech", "Television", "Tennis", "Travel", "UI - UX", "Web Development", "iOS Development",
]
AWESOME_COUNTRIES = [
    "Australia", "Bangladesh", "Brazil", "Canada", "France", "Germany", "Hong Kong SAR China", "India", "Indonesia",
    "Iran", "Ireland", "Italy", "Japan", "Mexico", "Myanmar (Burma)", "Nigeria", "Pakistan", "Philippines", "Poland",
    "Russia", "South Africa", "Spain", "Ukraine", "United Kingdom", "United States",
]
# English category names from awesome-rss-feeds → the Chinese tag shown in the UI.
CATEGORY_ZH = {
    "Android Development": "安卓开发", "Android": "安卓", "Animal & Wildlife": "动物", "Apple": "苹果",
    "Architecture": "建筑", "Beauty": "美妆", "Books": "读书", "Business & Economy": "商业财经", "Cars": "汽车",
    "Chess": "国际象棋", "Cricket": "板球", "Cryptocurrency": "加密货币", "Cyber security": "网络安全", "DIY": "DIY",
    "Environment": "环境", "Fashion": "时尚", "Food": "美食", "Football": "足球", "Funny": "搞笑", "Gaming": "游戏",
    "History": "历史", "Interior design": "室内设计", "Memes": "梗图", "Movies": "电影", "Music": "音乐",
    "Nature": "自然", "News": "新闻", "Personal finance": "个人理财", "Photography": "摄影", "Programming": "编程",
    "Science": "科学", "Space": "航天", "Sports": "体育", "Startups": "创业", "Tech": "科技", "Television": "电视剧",
    "Tennis": "网球", "Travel": "旅行", "UI - UX": "设计", "Web Development": "前端", "iOS Development": "iOS 开发",
    "Business": "商业财经", "Technology": "科技", "Entertainment": "娱乐", "Health": "健康", "Politics": "政治",
    "World": "国际", "Lifestyle": "生活方式", "Top Stories": "新闻",
}
# RSSHub route categories → Chinese tag.
RSSHUB_CATEGORY_ZH = {
    "university": "高校", "new-media": "新媒体", "social-media": "社交媒体", "programming": "编程",
    "traditional-media": "传统媒体", "multimedia": "音视频", "government": "政务", "finance": "财经", "game": "游戏",
    "other": "其他", "program-update": "软件更新", "blog": "博客", "anime": "动漫", "bbs": "论坛", "picture": "图片",
    "shopping": "购物", "study": "学习", "travel": "旅行", "reading": "阅读", "journal": "学术期刊",
    "forecast": "预报", "design": "设计", "live": "直播", "sport": "体育",
}

# Hand-picked AI and tech sources. "rsshub" entries are routes on the configured instance.
CURATED: list[dict] = [
    # AI labs and companies
    {"title": "OpenAI News", "url": "https://openai.com/news/rss.xml", "site": "https://openai.com/news", "tags": ["AI", "AI 官方"]},
    {"title": "Google AI Blog", "url": "https://blog.google/technology/ai/rss/", "site": "https://blog.google/technology/ai/", "tags": ["AI", "AI 官方"]},
    {"title": "Google DeepMind", "url": "https://deepmind.google/blog/rss.xml", "site": "https://deepmind.google/discover/blog/", "tags": ["AI", "AI 官方"]},
    {"title": "Google Research", "url": "https://research.google/blog/rss/", "site": "https://research.google/blog/", "tags": ["AI", "AI 官方"]},
    {"title": "Hugging Face Blog", "url": "https://huggingface.co/blog/feed.xml", "site": "https://huggingface.co/blog", "tags": ["AI", "AI 官方", "开源"]},
    {"title": "Microsoft Research", "url": "https://www.microsoft.com/en-us/research/feed/", "site": "https://www.microsoft.com/en-us/research/", "tags": ["AI", "AI 官方"]},
    {"title": "NVIDIA Technical Blog", "url": "https://developer.nvidia.com/blog/feed", "site": "https://developer.nvidia.com/blog", "tags": ["AI", "AI 官方"]},
    {"title": "AWS Machine Learning Blog", "url": "https://aws.amazon.com/blogs/machine-learning/feed/", "site": "https://aws.amazon.com/blogs/machine-learning/", "tags": ["AI", "AI 官方"]},
    {"title": "GitHub Blog", "url": "https://github.blog/feed/", "site": "https://github.blog", "tags": ["编程", "官方"]},
    {"title": "The Cloudflare Blog", "url": "https://blog.cloudflare.com/rss/", "site": "https://blog.cloudflare.com", "tags": ["编程", "官方"]},
    {"title": "LangChain Blog", "url": "https://www.langchain.com/blog/rss.xml", "site": "https://www.langchain.com/blog", "tags": ["AI", "开源"]},
    {"title": "Ollama Blog", "url": "https://ollama.com/blog/rss.xml", "site": "https://ollama.com/blog", "tags": ["AI", "开源"]},
    # AI people and newsletters
    {"title": "Simon Willison's Weblog", "url": "https://simonwillison.net/atom/everything/", "site": "https://simonwillison.net", "tags": ["AI", "AI 观点", "个人博客"]},
    {"title": "Andrej Karpathy", "url": "https://karpathy.bearblog.dev/feed/", "site": "https://karpathy.bearblog.dev", "tags": ["AI", "AI 观点", "个人博客"]},
    {"title": "Lil'Log (Lilian Weng)", "url": "https://lilianweng.github.io/index.xml", "site": "https://lilianweng.github.io", "tags": ["AI", "AI 观点", "个人博客"]},
    {"title": "Sebastian Raschka – Ahead of AI", "url": "https://magazine.sebastianraschka.com/feed", "site": "https://magazine.sebastianraschka.com", "tags": ["AI", "AI 观点", "Newsletter"]},
    {"title": "Interconnects (Nathan Lambert)", "url": "https://www.interconnects.ai/feed", "site": "https://www.interconnects.ai", "tags": ["AI", "AI 观点", "Newsletter"]},
    {"title": "Latent Space", "url": "https://www.latent.space/feed", "site": "https://www.latent.space", "tags": ["AI", "播客", "Newsletter"]},
    {"title": "Import AI (Jack Clark)", "url": "https://importai.substack.com/feed", "site": "https://jack-clark.net", "tags": ["AI", "AI 观点", "Newsletter"]},
    {"title": "One Useful Thing (Ethan Mollick)", "url": "https://www.oneusefulthing.org/feed", "site": "https://www.oneusefulthing.org", "tags": ["AI", "AI 观点", "Newsletter"]},
    {"title": "The Rundown AI", "url": "https://rss.beehiiv.com/feeds/2R3C6Bt5wj.xml", "site": "https://www.therundown.ai", "tags": ["AI", "AI 快讯", "Newsletter"]},
    {"title": "Sam Altman", "url": "https://blog.samaltman.com/posts.atom", "site": "https://blog.samaltman.com", "tags": ["AI", "AI 观点", "个人博客"]},
    {"title": "Paul Graham Essays", "url": "http://www.aaronsw.com/2002/feeds/pgessays.rss", "site": "https://paulgraham.com", "tags": ["创业", "个人博客"]},
    {"title": "Stratechery", "url": "https://stratechery.com/feed/", "site": "https://stratechery.com", "tags": ["科技", "商业财经"]},
    # Papers
    {"title": "arXiv cs.AI", "url": "https://rss.arxiv.org/rss/cs.AI", "site": "https://arxiv.org/list/cs.AI/recent", "tags": ["AI", "论文"]},
    {"title": "arXiv cs.CL（计算语言学）", "url": "https://rss.arxiv.org/rss/cs.CL", "site": "https://arxiv.org/list/cs.CL/recent", "tags": ["AI", "论文"]},
    {"title": "arXiv cs.LG（机器学习）", "url": "https://rss.arxiv.org/rss/cs.LG", "site": "https://arxiv.org/list/cs.LG/recent", "tags": ["AI", "论文"]},
    {"title": "arXiv cs.CV（计算机视觉）", "url": "https://rss.arxiv.org/rss/cs.CV", "site": "https://arxiv.org/list/cs.CV/recent", "tags": ["AI", "论文"]},
    # Tech news and communities
    {"title": "Hacker News 首页", "url": "https://hnrss.org/frontpage", "site": "https://news.ycombinator.com", "tags": ["科技", "社区"]},
    {"title": "Hacker News 100 分以上", "url": "https://hnrss.org/newest?points=100", "site": "https://news.ycombinator.com", "tags": ["科技", "社区"]},
    {"title": "Hacker News Show HN", "url": "https://hnrss.org/show", "site": "https://news.ycombinator.com/show", "tags": ["科技", "社区", "创业"]},
    {"title": "Lobsters", "url": "https://lobste.rs/rss", "site": "https://lobste.rs", "tags": ["编程", "社区"]},
    {"title": "The Verge", "url": "https://www.theverge.com/rss/index.xml", "site": "https://www.theverge.com", "tags": ["科技", "新闻"]},
    {"title": "TechCrunch", "url": "https://techcrunch.com/feed/", "site": "https://techcrunch.com", "tags": ["科技", "创业"]},
    {"title": "TechCrunch AI", "url": "https://techcrunch.com/category/artificial-intelligence/feed/", "site": "https://techcrunch.com/category/artificial-intelligence/", "tags": ["AI", "新闻"]},
    {"title": "Ars Technica", "url": "https://feeds.arstechnica.com/arstechnica/index", "site": "https://arstechnica.com", "tags": ["科技", "新闻"]},
    {"title": "MIT Technology Review", "url": "https://www.technologyreview.com/feed/", "site": "https://www.technologyreview.com", "tags": ["科技", "AI"]},
    {"title": "Wired", "url": "https://www.wired.com/feed/rss", "site": "https://www.wired.com", "tags": ["科技", "新闻"]},
    {"title": "Product Hunt", "url": "https://www.producthunt.com/feed", "site": "https://www.producthunt.com", "tags": ["产品", "创业"]},
    # Chinese tech
    {"title": "少数派", "url": "https://sspai.com/feed", "site": "https://sspai.com", "tags": ["科技", "中文"]},
    {"title": "爱范儿", "url": "https://www.ifanr.com/feed", "site": "https://www.ifanr.com", "tags": ["科技", "中文"]},
    {"title": "36氪快讯", "rsshub": "/36kr/newsflashes", "site": "https://36kr.com/newsflashes", "tags": ["科技", "创业", "中文"]},
    {"title": "IT之家", "url": "https://www.ithome.com/rss/", "site": "https://www.ithome.com", "tags": ["科技", "中文"]},
    {"title": "V2EX 最热", "url": "https://www.v2ex.com/index.xml", "site": "https://www.v2ex.com", "tags": ["社区", "中文"]},
    {"title": "阮一峰的网络日志", "url": "https://www.ruanyifeng.com/blog/atom.xml", "site": "https://www.ruanyifeng.com/blog/", "tags": ["编程", "个人博客", "中文"]},
    {"title": "宝玉的分享", "url": "https://baoyu.io/feed.xml", "site": "https://baoyu.io", "tags": ["AI", "AI 观点", "中文"]},
    {"title": "量子位", "rsshub": "/qbitai/category/资讯", "site": "https://www.qbitai.com", "tags": ["AI", "中文"]},
    {"title": "GitHub Trending（每日）", "rsshub": "/github/trending/daily/any", "site": "https://github.com/trending", "tags": ["编程", "开源"]},
]


def fetch(url: str, timeout: float = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def raw(repo: str, path: str) -> bytes:
    return fetch(f"{RAW}/{repo}/{urllib.parse.quote(path)}")


def host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def ident(*parts: str) -> str:
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()[:12]


def clean(text: str, limit: int = 240) -> str:
    text = re.sub(r":::\s*\w*", " ", text or "")
    text = re.sub(r"^\s*\|.*$", " ", text, flags=re.M)  # markdown tables
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # markdown links → text
    text = re.sub(r"[`*_>#]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def has_cjk(text: str) -> bool:
    return bool(re.search(r"[一-鿿]", text or ""))


# ---------------------------------------------------------------- sources
def rsshub() -> list[dict]:
    data = json.loads(fetch(f"{RAW}/DIYgod/RSSHub/gh-pages/build/routes.json", timeout=120))
    out = []
    for ns, spec in data.items():
        ns_name = str(spec.get("name") or ns)
        ns_url = str(spec.get("url") or "")
        lang = str(spec.get("lang") or "")
        for path, r in (spec.get("routes") or {}).items():
            full = f"/{ns}{path}" if not path.startswith(f"/{ns}/") else path
            example = str(r.get("example") or "")
            params = {k: clean(str(v), 160) for k, v in (r.get("parameters") or {}).items() if isinstance(v, (str, int))}
            required = [p for p in re.findall(r":(\w+)(\{[^}]*\})?(\?)?", full) if not p[2]]
            name = str(r.get("name") or "").strip()
            title = f"{ns_name} · {name}" if name and name not in ns_name else (name or ns_name)
            site = str(r.get("url") or ns_url or "")
            if site and not site.startswith("http"):
                site = "https://" + site
            cats = [RSSHUB_CATEGORY_ZH.get(c, c) for c in (r.get("categories") or spec.get("categories") or [])]
            features = r.get("features") or {}
            out.append({
                "id": "rh_" + ident(full),
                "type": "rsshub",
                "title": title[:120],
                "description": clean(str(r.get("description") or "")),
                "site": site,
                "route": full,
                "example": example if example.startswith("/") else "",
                "params": params,
                "required": [p[0] for p in required],
                "tags": list(dict.fromkeys(cats)),
                "lang": "zh" if lang.startswith("zh") or has_cjk(title) else (lang[:2] or "en"),
                "source": "RSSHub",
                "needs_config": bool(features.get("requireConfig")),
                "anti_crawler": bool(features.get("antiCrawler")),
            })
    return out


def opml_feeds(blob: bytes, source: str, tags: list[str], lang: str, groups: bool = True) -> list[dict]:
    out = []
    # Some lists carry bare "&" in titles; escape those that do not start an entity.
    blob = re.sub(rb"&(?!(?:[a-zA-Z]+|#\d+|#x[0-9a-fA-F]+);)", b"&amp;", blob)
    root = ET.fromstring(blob)

    def walk(node: ET.Element, group: str | None):
        for child in node.findall("outline"):
            url = child.get("xmlUrl") or child.get("xmlurl")
            label = (child.get("title") or child.get("text") or "").strip()
            if url:
                extra = [CATEGORY_ZH.get(group, group)] if group and groups else []
                out.append({
                    "type": "feed", "title": label or host(url), "url": url.strip(),
                    "site": (child.get("htmlUrl") or child.get("htmlurl") or "").strip(),
                    "description": clean(child.get("description") or ""),
                    "tags": list(dict.fromkeys([*tags, *extra])), "lang": "zh" if has_cjk(label) else lang,
                    "source": source,
                })
            else:
                walk(child, label or group)

    body = root.find("body")
    if body is not None:
        walk(body, None)
    return out


def chinese_blogs() -> list[dict]:
    text = raw("timqian/chinese-independent-blogs", "master/blogs-original.csv").decode("utf-8", "replace")
    out = []
    for row in csv.reader(io.StringIO(text), skipinitialspace=True):
        if len(row) < 3 or row[0].strip() == "Introduction":
            continue
        title, site, feed = (c.strip() for c in row[:3])
        tags = [t.strip() for t in (row[3] if len(row) > 3 else "").split(";") if t.strip()]
        if feed.startswith("http"):
            out.append({"type": "feed", "title": title, "url": feed, "site": site, "description": "",
                        "tags": ["个人博客", "中文", *tags], "lang": "zh", "source": "中文独立博客"})
    return out


def awesome() -> list[dict]:
    out = []
    files = [(f"recommended/with_category/{n}.opml", CATEGORY_ZH.get(n, n)) for n in AWESOME_RECOMMENDED]
    files += [(f"countries/with_category/{n}.opml", n) for n in AWESOME_COUNTRIES]
    for path, tag in files:
        try:
            out += opml_feeds(raw("plenaryapp/awesome-rss-feeds", f"master/{path}"), "awesome-rss-feeds", [tag], "en")
        except (ET.ParseError, OSError) as exc:
            print(f"  skip {path}: {exc}", file=sys.stderr)
    return out


def engineering() -> list[dict]:
    return opml_feeds(raw("kilimchoi/engineering-blogs", "master/engineering_blogs.opml"), "工程博客",
                      ["编程", "工程博客"], "en", groups=False)


def hn_blogs() -> list[dict]:
    return opml_feeds(raw("outcoldman/hackernews-personal-blogs", "master/list.opml"), "HN 个人博客",
                      ["个人博客", "科技"], "en", groups=False)


def curated() -> list[dict]:
    out = []
    for c in CURATED:
        tags = ["精选", *c["tags"]]
        if c.get("rsshub"):
            out.append({"id": "cu_" + ident(c["rsshub"]), "type": "rsshub", "title": c["title"], "description": "",
                        "site": c["site"], "route": c["rsshub"], "example": c["rsshub"], "params": {}, "required": [],
                        "tags": tags, "lang": "zh" if "中文" in tags else "en", "source": "精选",
                        "needs_config": False, "anti_crawler": False, "featured": True})
        else:
            out.append({"type": "feed", "title": c["title"], "url": c["url"], "site": c["site"], "description": "",
                        "tags": tags, "lang": "zh" if "中文" in tags else "en", "source": "精选", "featured": True})
    return out


def verify(entries: list[dict]) -> None:
    for e in entries:
        if e["type"] != "feed":
            continue
        try:
            body = fetch(e["url"], timeout=20)[:2000].lower()
            ok = b"<rss" in body or b"<feed" in body or b"<rdf" in body
            print(("ok   " if ok else "?    ") + e["url"])
        except Exception as exc:  # noqa: BLE001 - report and continue
            print(f"FAIL {e['url']}  {type(exc).__name__}: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true", help="probe each curated feed URL")
    args = parser.parse_args()

    entries: list[dict] = curated()
    if args.verify:
        verify(entries)
    for label, fn in (("RSSHub", rsshub), ("中文独立博客", chinese_blogs), ("awesome-rss-feeds", awesome),
                      ("工程博客", engineering), ("HN 个人博客", hn_blogs)):
        try:
            got = fn()
        except Exception as exc:  # noqa: BLE001 - one dead list should not kill the build
            print(f"skip {label}: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        print(f"{label}: {len(got)}")
        entries += got

    # Same feed URL from several lists: keep the first (curated wins), merge tags.
    seen: dict[str, dict] = {}
    for e in entries:
        key = e.get("route") or re.sub(r"^https?://(www\.)?", "", e.get("url", "")).rstrip("/").lower()
        if not key:
            continue
        if key in seen:
            seen[key]["tags"] = list(dict.fromkeys([*seen[key]["tags"], *e["tags"]]))
            continue
        e.setdefault("id", "fd_" + ident(key))
        seen[key] = e
    final = list(seen.values())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"version": 1, "entries": final}, ensure_ascii=False, separators=(",", ":")).encode()
    OUT.write_bytes(gzip.compress(payload, 9))
    print(f"wrote {len(final)} entries, {OUT.stat().st_size // 1024} KB → {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
