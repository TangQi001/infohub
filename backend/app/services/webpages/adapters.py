"""Host-specific hints; unknown hosts always use the generic extractor."""
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class SiteAdapter:
    name: str
    hosts: tuple[str, ...]
    selectors: tuple[str, ...]
    remove: tuple[str, ...] = ()
    feeds: tuple[str, ...] = ()
    links: tuple[str, ...] = ()


ADAPTERS = (
    SiteAdapter("huggingface", ("huggingface.co",), (".blog-content", ".model-card", ".prose", "article"),
                feeds=("/blog/feed.xml",), links=('a[href^="/blog/"]',)),
    SiteAdapter("openai", ("openai.com",), ('[data-component="RichText"]', ".prose", "main", "article"), feeds=("/news/rss.xml",)),
    # Both sites split one article across several rich-text elements. Select
    # their common article/main ancestor, never just the first paragraph block.
    SiteAdapter("google", ("blog.google", "deepmind.google"), ("article", "main"),
                remove=(".news-group", ".uni-related-articles", ".article-social", ".uni-article-social-share", ".uni-newsletter-signup")),
    SiteAdapter("github", ("github.com",), ("article.markdown-body", ".markdown-body", "#readme article")),
    SiteAdapter("substack", ("substack.com",), (".available-content", ".body.markup", ".post-content"), feeds=("/feed",)),
    SiteAdapter("medium", ("medium.com", "towardsdatascience.com"), ("article",), feeds=("/feed",)),
    SiteAdapter("posthaven", ("posthaven.com", "blog.samaltman.com"), (".post-body", ".post-content", "article"), feeds=("/posts.atom",)),
    SiteAdapter("bearblog", ("bearblog.dev",), ("main", "article"), feeds=("/feed/",)),
    SiteAdapter("rundown", ("therundown.ai",), (".body.markup", ".post-content", "article", "main"), feeds=("/feed",)),
    SiteAdapter("ruanyifeng", ("ruanyifeng.com",), ("#main-content", ".entry-content"), feeds=("/blog/atom.xml",)),
)


def adapter_for(url: str) -> SiteAdapter | None:
    host = (urlsplit(url).hostname or "").lower()
    return next((a for a in ADAPTERS if any(host == domain or host.endswith("." + domain) for domain in a.hosts)), None)
