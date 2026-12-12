"""Public-page framework regressions using fixtures and an isolated database."""
import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

try:
    from owner import own_all
except ImportError:
    from tests.owner import own_all
from app.api.routes import router
from app.collectors.website import WebsiteCollector
from app.db import get_db
from app.models import Entry, Feed, FeedKind, Folder
from app.services.webpages import Article, Document, PageFetchError, effective_content
from app.services.webpages.adapters import adapter_for
from app.services.webpages.discovery import discover
from app.services.webpages.extract import clean_html, extract_article
from app.services.webpages.network import fetch_document, validate_url
from app.services.webpages.queue import claim, complete, enqueue, prefetch
from app.services.webpages.worker import fetch_article

URL = "https://example.com/blog/story"
BODY = "This article explains a useful research technique with reproducible examples. " * 25
HTML = f"<html><title>Research article</title><nav>MENU</nav><main><article><h1>Research article</h1><p>{BODY}</p><pre><code>x = 1\ny = 2</code></pre></article></main><footer>FOOTER</footer></html>"
RSS = '<rss version="2.0"><channel><title>Example research</title><link>https://example.com</link><item><guid>1</guid><title>Story</title><link>https://example.com/blog/story</link></item></channel></rss>'


class ExtractionTests(unittest.TestCase):
    def test_huggingface_uses_blog_body_and_preserves_code(self):
        html = HTML.replace("<article>", '<article><div class="blog-content">').replace("</article>", "</div></article>")
        article = extract_article(Document("https://huggingface.co/blog/test", html))
        self.assertEqual(article.adapter, "huggingface")
        self.assertIn("x = 1\ny = 2", article.text)
        self.assertNotIn("MENU", article.text)
        self.assertNotIn("FOOTER", article.text)

    def test_unknown_website_has_generic_extraction(self):
        article = extract_article(Document(URL, HTML))
        self.assertEqual(article.adapter, "generic")
        self.assertIn(BODY.strip(), article.text)

    def test_google_article_keeps_every_rich_text_section(self):
        html = '<main><article><div class="rich-text"><p>' + BODY + '</p></div><div class="rich-text"><p>LAST_SECTION ' + BODY + '</p></div></article></main>'
        article = extract_article(Document("https://blog.google/article", html))
        self.assertIn("LAST_SECTION", article.text)
        self.assertGreater(len(article.text), len(BODY) * 1.9)

    def test_adapter_host_matching_does_not_match_impostors(self):
        self.assertIsNone(adapter_for("https://huggingface.co.example.org/blog/test"))
        self.assertEqual(adapter_for("https://blog.google/path").name, "google")

    def test_jsonld_recovers_hidden_full_body(self):
        html = '<title>Demo</title><main><p>Teaser</p></main><script type="application/ld+json">' + json.dumps({"@graph": [{"@type": "Article", "headline": "Full title", "articleBody": BODY}]}) + '</script>'
        article = extract_article(Document(URL, html))
        self.assertEqual(article.text, BODY.strip())
        self.assertEqual(article.title, "Full title")

    def test_relative_links_lazy_images_and_unsafe_markup(self):
        html, text = clean_html('<p onclick="bad()">Article <a href="../next">next</a><a href="javascript:bad()">bad</a></p><img data-src="/image.png" onerror="bad()"><script>BAD_SCRIPT</script><form><input></form>', URL)
        self.assertIn('href="https://example.com/next"', html)
        self.assertIn('src="https://example.com/image.png"', html)
        for bad in ("onclick", "onerror", "javascript:", "BAD_SCRIPT", "<form"):
            self.assertNotIn(bad, html)

    def test_challenge_and_empty_shell_are_not_saved_as_articles(self):
        for html in ('<title>Just a moment...</title><main>' + BODY + '</main>', '<div id="app"></div>'):
            with self.subTest(html=html[:30]), self.assertRaises(PageFetchError) as caught:
                extract_article(Document(URL, html))
            self.assertTrue(caught.exception.render)

    def test_login_form_is_reported(self):
        with self.assertRaisesRegex(PageFetchError, "登录"):
            extract_article(Document(URL, '<main><p>' + BODY[:900] + '</p><form><input type="password"></form></main>'))

    def test_plain_text_is_supported(self):
        article = extract_article(Document(URL, BODY, "text/plain"))
        self.assertEqual(article.text, BODY.strip())


class NetworkTests(unittest.TestCase):
    @patch("app.services.webpages.network.validate_url", side_effect=lambda url: url)
    @patch("curl_cffi.requests.get")
    def test_openai_uses_chrome_fingerprint_after_cloudflare_challenge(self, get, validate):
        class Response:
            status_code = 200
            content = b"<html><main><p>" + BODY.encode() + b"</p></main></html>"
            headers = {"content-type": "text/html; charset=utf-8"}
            encoding = "utf-8"

        get.return_value = Response()
        document = fetch_document("https://openai.com/index/example", timeout=3)
        self.assertIn(BODY[:40], document.body)
        self.assertEqual(get.call_args.kwargs["impersonate"], "chrome")

    def test_private_targets_and_unsafe_schemes_are_rejected(self):
        for url in ("file:///etc/passwd", "http://localhost/a", "http://127.0.0.1/a", "http://169.254.169.254/latest", "http://10.0.0.1/", "http://[::1]/", "https://user:password@example.com"):
            with self.subTest(url=url), self.assertRaises(PageFetchError):
                validate_url(url, resolve=False)

    def test_dns_resolution_to_private_ip_is_rejected(self):
        with patch("app.services.webpages.network.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.1.2", 443))]):
            with self.assertRaises(PageFetchError):
                validate_url(URL)

    def transport(self, handler):
        return patch("app.services.webpages.network.http_client", side_effect=lambda *a, **k: httpx.Client(transport=httpx.MockTransport(handler)))

    @patch("app.services.webpages.network.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))])
    def test_redirect_is_validated_before_following(self, dns):
        requested = []
        def handler(request):
            requested.append(str(request.url))
            return httpx.Response(302, headers={"location": "http://127.0.0.1/private"})
        with self.transport(handler), self.assertRaises(PageFetchError):
            fetch_document(URL)
        self.assertEqual(requested, [URL])

    @patch("app.services.webpages.network.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))])
    def test_transient_http_error_is_classified(self, dns):
        with self.transport(lambda r: httpx.Response(429)), self.assertRaises(PageFetchError) as caught:
            fetch_document(URL)
        self.assertTrue(caught.exception.retryable)

    @patch("app.services.webpages.network.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))])
    @patch("app.services.webpages.network.MAX_BYTES", 200)
    def test_oversized_response_is_stopped(self, dns):
        with self.transport(lambda r: httpx.Response(200, text=HTML)), self.assertRaisesRegex(PageFetchError, "8 MB"):
            fetch_document(URL)

    @patch("app.services.webpages.worker.render_document", new_callable=AsyncMock)
    @patch("app.services.webpages.worker.fetch_document")
    def test_javascript_shell_uses_browser_fallback(self, fetch, render):
        fetch.return_value = Document(URL, '<div id="app"></div>')
        render.return_value = Document(URL, HTML)
        article = asyncio.run(fetch_article(URL))
        self.assertEqual(article.method, "browser")
        render.assert_awaited_once_with(URL)

    @patch("app.services.webpages.worker.render_document", new_callable=AsyncMock)
    @patch("app.services.webpages.worker.fetch_document", side_effect=PageFetchError("网页不存在"))
    def test_dead_page_does_not_launch_browser(self, fetch, render):
        with self.assertRaises(PageFetchError):
            asyncio.run(fetch_article(URL))
        render.assert_not_awaited()


class DiscoveryTests(unittest.TestCase):
    @patch("app.services.webpages.discovery.fetch_document")
    def test_blocked_homepage_can_use_official_feed(self, fetch):
        fetch.side_effect = [PageFetchError("HTTP 403", render=True), Document("https://openai.com/news/rss.xml", RSS)]
        self.assertEqual(discover("https://openai.com/")["candidates"][0]["kind"], "rss")

    @patch("app.services.webpages.discovery.fetch_document")
    def test_direct_feed_is_recognized(self, fetch):
        fetch.return_value = Document(URL, RSS, "application/rss+xml")
        result = discover(URL)
        self.assertEqual(result["candidates"][0]["kind"], "rss")
        self.assertEqual(result["candidates"][0]["title"], "Example research")

    @patch("app.services.webpages.discovery.fetch_document")
    def test_relative_autodiscovery_link(self, fetch):
        def get(url, **kw):
            if url == URL:
                return Document(URL, '<title>Blog</title><link rel="alternate" type="application/rss+xml" href="/blog/rss.xml">')
            if url == "https://example.com/blog/rss.xml":
                return Document(url, RSS)
            raise PageFetchError("not found")
        fetch.side_effect = get
        result = discover(URL)
        self.assertEqual(result["candidates"][0]["external_id"], "https://example.com/blog/rss.xml")

    @patch("app.services.webpages.discovery.fetch_document")
    def test_no_feed_offers_website_subscription(self, fetch):
        fetch.side_effect = lambda url, **kw: Document(URL, HTML) if url == URL else (_ for _ in ()).throw(PageFetchError("not found"))
        result = discover(URL)
        self.assertEqual(result["candidates"][0]["kind"], "website")

    @patch("app.collectors.website.fetch_document")
    def test_website_collects_only_same_site_article_links(self, fetch):
        fetch.return_value = Document(URL, '<main><h2><a href="/first">First research article</a></h2><h2><a href="/second">Second research article</a></h2><h2><a href="https://elsewhere.org/third">External unrelated article</a></h2></main>')
        feed = Feed(title="Blog", external_id=URL, kind=FeedKind.website)
        result = WebsiteCollector().fetch(feed)
        self.assertEqual([d.url for d in result], ["https://example.com/first", "https://example.com/second"])

    @patch("app.collectors.website.fetch_document")
    def test_single_page_versions_are_stable_until_content_changes(self, fetch):
        feed = Feed(title="Blog", external_id=URL, kind=FeedKind.website)
        fetch.return_value = Document(URL, HTML)
        first = WebsiteCollector().fetch(feed)[0]
        self.assertEqual(WebsiteCollector().fetch(feed)[0].external_id, first.external_id)
        fetch.return_value = Document(URL, HTML.replace("technique", "method"))
        self.assertNotEqual(WebsiteCollector().fetch(feed)[0].external_id, first.external_id)


class QueueAndApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        for table in (Feed.__table__, Entry.__table__, Folder.__table__):
            table.create(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.feed = Feed(title="Blog", kind=FeedKind.rss, external_id=URL)
        self.db.add(self.feed)
        self.db.flush()
        self.entry = Entry(feed_id=self.feed.id, external_id="a", title="Story", url=URL,
                           content_text="Feed teaser", content_html="<p>Feed teaser</p>", published_at=datetime.now(timezone.utc), is_read=True, is_starred=True)
        self.db.add(self.entry)
        own_all(self.engine, self.db)
        self.db.commit()
        app = FastAPI()
        app.include_router(router, prefix="/api")
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.conf = patch("app.api.routes.runtime_settings.load", return_value={"webpage_fetch_enabled": True, "translate_target_lang": "zh-CN"})
        self.conf.start()

    def tearDown(self):
        self.conf.stop()
        self.client.close()
        self.db.close()
        self.engine.dispose()

    def run_job(self):
        enqueue(self.db, self.entry)
        self.db.commit()
        job = claim(self.db)
        self.db.commit()
        complete(self.db, job, Article(URL, "Full title", f"<p>{BODY}</p>", BODY, "generic"))
        self.db.commit()
        return job

    def test_completed_page_does_not_overwrite_feed_or_read_flags(self):
        self.run_job()
        self.assertEqual(self.entry.content_text, "Feed teaser")
        self.assertTrue(self.entry.is_read and self.entry.is_starred)
        self.assertEqual(effective_content(self.entry)[1], BODY)
        self.assertEqual(self.entry.page_status, "ready")

    def test_long_html_only_feed_is_preserved_over_shorter_extraction(self):
        self.entry.content_text = None
        self.entry.content_html = f"<p>{BODY * 3}</p>"
        self.db.commit()
        self.run_job()
        self.assertEqual(self.entry.page_method, "feed")
        self.assertEqual(self.entry.page_content_text, (BODY * 3).strip())

    def test_pending_job_is_deduplicated_and_promoted(self):
        enqueue(self.db, self.entry, priority=0)
        enqueue(self.db, self.entry)
        self.assertEqual(self.entry.page_priority, 100)
        self.db.commit()
        self.assertIsNotNone(claim(self.db))
        self.db.commit()
        self.assertIsNone(claim(self.db))

    def test_transient_failure_retries_and_keeps_previous_cached_body(self):
        self.run_job()
        enqueue(self.db, self.entry, force=True)
        self.db.commit()
        job = claim(self.db)
        self.db.commit()
        complete(self.db, job, error=PageFetchError("timeout", retryable=True))
        self.db.commit()
        self.assertEqual(self.entry.page_status, "failed")
        self.assertIsNotNone(self.entry.page_retry_at)
        self.assertEqual(effective_content(self.entry)[1], BODY)
        self.assertIsNone(claim(self.db))

    def test_page_response_search_and_translation_use_full_body(self):
        self.run_job()
        result = self.client.get(f"/api/entries/{self.entry.id}").json()
        self.assertEqual(result["content_text"], BODY.strip())
        self.assertEqual(result["page_status"], "ready")
        self.assertEqual(len(self.client.get('/api/entries', params={"search": "reproducible"}).json()), 1)
        with patch("app.api.routes.translate", return_value="完整译文") as translator:
            response = self.client.post(f"/api/entries/{self.entry.id}/translate")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(translator.call_args_list[0].args[0], BODY.strip())

    def test_new_body_marks_old_translation_incomplete(self):
        self.entry.translation = "旧简介译文"
        self.entry.translation_source_chars = 10000
        self.entry.summary = "Old teaser summary"
        self.db.commit()
        self.run_job()
        self.assertEqual(self.entry.translation, "旧简介译文")
        self.assertEqual(self.entry.translation_source_chars, 0)
        self.assertIsNone(self.entry.summary)
        self.assertTrue(self.client.get(f"/api/entries/{self.entry.id}").json()["translation_is_partial"])

    def test_new_body_requeues_background_translation_even_without_old_translation(self):
        # 简介没译过（比如简介为空或已是中文，翻译环节直接标了「已处理」），
        # 完整正文到了之后也要重新交给后台翻译，而不是等用户打开详情页。
        self.entry.translated_at = datetime.now(timezone.utc)
        self.db.commit()
        self.run_job()
        self.assertIsNone(self.entry.translated_at)

    def test_api_queues_without_network_and_retains_feed_excerpt(self):
        response = self.client.post(f"/api/entries/{self.entry.id}/fetch-content")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["page_status"], "pending")
        self.assertEqual(response.json()["content_text"], "Feed teaser")

    @patch("app.api.routes._initial_feed_fetch")
    def test_add_website_normalizes_url_and_initially_collects(self, initial):
        response = self.client.post('/api/feeds', json={"kind": "website", "external_id": "https://another.example/path#fragment", "title": "Another site"})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["external_id"], "https://another.example/path")
        initial.assert_called_once_with(response.json()["id"])

    def test_prefetch_covers_each_active_feed_and_keeps_manual_priority(self):
        enqueue(self.db, self.entry)
        self.db.commit()
        self.assertEqual(prefetch(self.db), 0)
        self.assertEqual(self.entry.page_priority, 100)


if __name__ == "__main__":
    unittest.main()
