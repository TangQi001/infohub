"""Public-page retrieval: bounded HTTP, site adapters, extraction and rendering.

The API queues work; the browser service consumes it. A feed's original body
is retained independently of this cache. Add selectors in adapters.py without
changing the API, reader, queue or network layer.
"""
from dataclasses import dataclass


class PageFetchError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False, render: bool = False):
        super().__init__(message)
        self.retryable = retryable
        self.render = render


@dataclass(frozen=True)
class Document:
    url: str
    body: str
    content_type: str = "text/html"


@dataclass(frozen=True)
class Article:
    url: str
    title: str
    html: str
    text: str
    adapter: str
    method: str = "http"


AUTO_KINDS = frozenset({"rss", "website", "hackernews", "github_trending"})


def effective_content(entry) -> tuple[str | None, str | None]:
    if getattr(entry, "page_content_text", None):
        return entry.page_content_html, entry.page_content_text
    return entry.content_html, entry.content_text
