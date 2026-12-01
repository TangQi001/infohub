"""Two bounded consumers in the browser service, independent of publishing."""
from __future__ import annotations

import asyncio
import logging

from ...config import settings
from ...db import session_scope
from .. import runtime_settings
from . import Document, PageFetchError
from .extract import extract_article
from .network import MAX_BYTES, fetch_document, validate_url
from .queue import claim, complete, prefetch

logger = logging.getLogger(__name__)


async def render_document(url: str) -> Document:
    from ...modules.browser import runtime

    url = await asyncio.to_thread(validate_url, url)
    async with runtime.browser(headless=True, proxy=settings.proxy_or_none) as browser:
        context = await browser.new_context(locale="en-US", service_workers="block")
        checked: dict[str, bool] = {}

        async def route_request(route):
            request = route.request
            if request.resource_type in {"image", "media", "font"}:
                await route.abort()
                return
            try:
                from urllib.parse import urlsplit
                host = urlsplit(request.url).netloc
                if host not in checked:
                    await asyncio.to_thread(validate_url, request.url)
                    checked[host] = True
                await route.continue_()
            except PageFetchError:
                await route.abort()

        await context.route("**/*", route_request)
        page = await context.new_page()
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            # Hydrated blogs often add their article after DOMContentLoaded.
            try:
                await page.wait_for_function("() => { const x = document.querySelector('article,main,[role=main],.prose'); return x && x.innerText.length > 400 }", timeout=7000)
            except Exception:
                pass
            await page.wait_for_timeout(750)
            final_url = await asyncio.to_thread(validate_url, page.url)
            html = await page.content()
            if len(html.encode()) > MAX_BYTES:
                raise PageFetchError("渲染后的网页超过 8 MB")
            if response and response.status >= 400:
                raise PageFetchError(f"浏览器仍无法打开网页（HTTP {response.status}），可能需要登录或验证", retryable=response.status == 429 or response.status >= 500)
            return Document(final_url, html)
        except PageFetchError:
            raise
        except Exception as exc:
            raise PageFetchError(f"浏览器读取网页失败（{type(exc).__name__}）", retryable=True) from exc
        finally:
            await context.close()


async def fetch_article(url: str, *, browser_fallback: bool = True):
    try:
        document = await asyncio.to_thread(fetch_document, url)
        return await asyncio.to_thread(extract_article, document)
    except PageFetchError as first:
        if not first.render or not browser_fallback:
            raise
        try:
            document = await render_document(url)
            return await asyncio.to_thread(extract_article, document, method="browser")
        except PageFetchError as last:
            raise PageFetchError(f"{first}；{last}", retryable=last.retryable) from last


def _next_job():
    with session_scope() as db:
        conf = runtime_settings.load(db)
        if not conf.get("webpage_fetch_enabled", True):
            return None, conf
        return claim(db), conf


def _finish(job, article, error):
    with session_scope() as db:
        complete(db, job, article, error)


async def _consumer():
    while True:
        job = None
        try:
            job, conf = await asyncio.to_thread(_next_job)
            if job is None:
                await asyncio.sleep(1)
                continue
            article, error = None, None
            try:
                article = await asyncio.wait_for(fetch_article(job.url, browser_fallback=conf.get("webpage_browser_fallback", True)), timeout=90)
            except PageFetchError as exc:
                error = exc
            except TimeoutError:
                error = PageFetchError("网页抓取超时，将稍后重试", retryable=True)
            except Exception as exc:
                logger.exception("page fetch failed entry=%s", job.entry_id)
                error = PageFetchError(f"网页抓取失败（{type(exc).__name__}）", retryable=True)
            await asyncio.to_thread(_finish, job, article, error)
            logger.info("webpage entry=%s status=%s chars=%s", job.entry_id, "failed" if error else "ready", len(article.text) if article else 0)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("page queue pass failed")
            await asyncio.sleep(5)


def _prefetch():
    with session_scope() as db:
        conf = runtime_settings.load(db)
        if conf.get("webpage_fetch_enabled", True) and conf.get("webpage_prefetch_enabled", True):
            return prefetch(db, per_feed=max(1, min(10, int(conf.get("webpage_prefetch_per_feed") or 2))))
    return 0


async def _prefetch_loop():
    while True:
        try:
            await asyncio.to_thread(_prefetch)
        except Exception:
            logger.exception("page prefetch scheduling failed")
        await asyncio.sleep(60)


async def run_worker():
    await asyncio.gather(_consumer(), _consumer(), _prefetch_loop())
