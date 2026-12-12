"""An independent HTTP-only README lane; never waits behind account browsers."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urljoin

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select

from ...collectors.base import http_client
from ...db import session_scope
from ...models import Entry, Feed, FeedKind
from .. import runtime_settings
from . import Article, Document, PageFetchError
from .extract import clean_html, extract_article
from .network import MAX_BYTES, fetch_document
from .queue import claim, complete, enqueue

logger = logging.getLogger(__name__)
ADAPTER = 'github-readme-v2'


def repository(url: str) -> str | None:
    parsed = urlsplit(url)
    if parsed.scheme not in {'http', 'https'} or parsed.hostname != 'github.com' or parsed.username:
        return None
    match = re.fullmatch(r'/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?', parsed.path)
    return '/'.join(match.groups()).removesuffix('.git') if match else None


def fetch_readme(url: str) -> Article:
    repo = repository(url)
    if not repo:
        raise PageFetchError('不是 GitHub 仓库主页')
    canonical = 'https://github.com/' + repo
    try:
        with http_client(timeout=20) as client:
            with client.stream('GET', 'https://api.github.com/repos/' + repo + '/readme',
                               headers={'Accept': 'application/vnd.github.html+json'}) as response:
                response.raise_for_status()
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise PageFetchError('README 超过 8 MB，已停止读取')
                    chunks.append(chunk)
                markup = b''.join(chunks).decode('utf-8', errors='replace')
            # Rendered README HTML can retain relative links/images. Resolve them
            # against the actual README path and default branch, not the repo URL.
            soup = BeautifulSoup(markup, 'html.parser')
            relative = any(not urlsplit(str(node.get(attr) or '')).scheme and not str(node.get(attr) or '').startswith(('/', '#'))
                           for node in soup.select('a[href],img[src]')
                           for attr in (['src'] if node.name == 'img' else ['href']))
            base = canonical + '/'
            if relative:
                metadata = client.get('https://api.github.com/repos/' + repo + '/readme',
                                      headers={'Accept': 'application/vnd.github+json'})
                metadata.raise_for_status()
                data = metadata.json()
                candidate = str(data.get('html_url') or '')
                if not candidate.startswith(canonical + '/blob/'):
                    raise PageFetchError('GitHub 没有返回可确认的 README 分支路径', retryable=True)
                base = candidate
            for img in soup.select('img[src]'):
                resolved = urljoin(base, str(img['src']))
                prefix = canonical + '/blob/'
                if resolved.startswith(prefix):
                    resolved = 'https://raw.githubusercontent.com/' + repo + '/' + resolved[len(prefix):]
                img['src'] = resolved
        html, text = clean_html(str(soup), base)
        if len(text) < 120:
            raise PageFetchError('仓库 README 内容过短')
        return Article(canonical, repo, html, text, ADAPTER, 'api')
    except (httpx.HTTPError, PageFetchError):
        # Public HTML remains useful when the unauthenticated API is rate-limited.
        document = fetch_document(canonical, timeout=20)
        soup = BeautifulSoup(document.body, 'html.parser')
        if not soup.select_one('article.markdown-body,.markdown-body,#readme article'):
            raise PageFetchError('未取得仓库 README，稍后可重新抓取；不会用导航或登录页面代替正文。', retryable=True)
        return extract_article(document)


def needs_repair(entry: Entry) -> bool:
    if not entry.url or not repository(entry.url) or entry.page_status != 'ready':
        return False
    prefix = entry.url.rstrip('/') + '/'
    return any(str(img.get('src') or '').startswith(prefix) and not str(img.get('src') or '').startswith(prefix + 'raw/')
               for img in BeautifulSoup(entry.page_content_html or '', 'html.parser').select('img[src]'))


def process_one(entry_id: int | None = None) -> bool:
    with session_scope() as db:
        conf = runtime_settings.load(db)
        if not conf.get('webpage_fetch_enabled', True):
            return False
        job = claim(db, entry_id=entry_id, github_only=True)
        if job is None:
            return False
        cached = db.scalar(select(Entry).where(Entry.url == job.url, Entry.id != job.entry_id,
            Entry.page_status == 'ready', Entry.page_method == 'api:' + ADAPTER,
            Entry.page_fetched_at > datetime.now(timezone.utc) - timedelta(hours=12))
            .order_by(Entry.page_fetched_at.desc()).limit(1))
        article = Article(job.url, '', cached.page_content_html or '', cached.page_content_text or '', ADAPTER, 'api') if cached else None
    error = None
    try:
        article = article or fetch_readme(job.url)
    except PageFetchError as exc:
        error = exc
    except Exception:
        error = PageFetchError('GitHub README 暂时无法读取，请稍后重试。', retryable=True)
    with session_scope() as db:
        complete(db, job, article, error)
    return True


def run_pass() -> int:
    """跑一轮 README 队列，返回这轮处理了几条。"""
    try:
        with session_scope() as db:
            conf = runtime_settings.load(db)
            if not conf.get('webpage_fetch_enabled', True):
                return
            for feed in db.scalars(select(Feed).where(Feed.kind == FeedKind.github_trending, Feed.is_active.is_(True))):
                for entry in db.scalars(select(Entry).where(Entry.feed_id == feed.id)
                                       .order_by(Entry.published_at.desc(), Entry.id.desc()).limit(10)):
                    if entry.page_status is None:
                        enqueue(db, entry, priority=0)
        done = 0
        for _ in range(4):
            if not process_one():
                break
            done += 1
        return done
    except Exception:
        logger.exception('GitHub README lane failed')
        return 0
