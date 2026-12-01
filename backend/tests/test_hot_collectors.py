"""Hot-list network regressions. All HTTP and database calls are mocked."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx

from app.collectors.base import http_client, run_collector
from app.collectors.douyin_hot import DouyinHotCollector, HOT_URL
from app.collectors.xhs_hot_60s import API_URL, FALLBACK_API_URLS, XhsHot60sCollector


def response(url, status=200, **payload):
    return httpx.Response(status, json=payload, request=httpx.Request("GET", url))


def feed():
    return SimpleNamespace(id=42, kind="hot", site_url=None, error_count=9,
                           is_active=True, last_error=None, last_fetched_at=None)


def client_with(*effects):
    client = MagicMock()
    client.__enter__.return_value = client
    client.get.side_effect = effects
    return client


class HotCollectorTests(unittest.TestCase):
    @patch("app.collectors.base.httpx.Client")
    @patch("app.collectors.base.settings", SimpleNamespace(proxy_or_none="http://proxy:7890"))
    def test_public_hot_urls_use_configured_proxy(self, client):
        for url in (HOT_URL, API_URL, *FALLBACK_API_URLS):
            http_client(url=url)
            self.assertEqual(client.call_args.kwargs["proxy"], "http://proxy:7890")

    @patch("app.collectors.douyin_hot.http_client")
    def test_douyin_real_topics_and_required_headers(self, factory):
        factory.return_value = client_with(response(HOT_URL, data={"word_list": [
            {"word": "秋天 & 旅行", "sentence_id": "123", "position": 1, "hot_value": 12345},
        ]}))
        items = DouyinHotCollector().fetch(feed())
        self.assertEqual(items[0].title, "#1 秋天 & 旅行")
        self.assertEqual(items[0].url, "https://www.douyin.com/hot/123")
        self.assertIn("秋天 &amp; 旅行", items[0].content_html)
        self.assertEqual(factory.call_args.kwargs["url"], HOT_URL)
        headers = factory.return_value.get.call_args.kwargs["headers"]
        self.assertEqual(headers["Referer"], "https://www.douyin.com/")

    @patch("app.collectors.douyin_hot.http_client")
    def test_douyin_temporary_failures_never_disable_feed(self, factory):
        for effect in (httpx.ConnectTimeout("fake IP"), response(HOT_URL, 429), response(HOT_URL, 503)):
            with self.subTest(effect=effect):
                factory.return_value = client_with(effect)
                f = feed()
                self.assertEqual(run_collector(MagicMock(), DouyinHotCollector(), f), 0)
                self.assertTrue(f.is_active)
                self.assertEqual(f.error_count, 9)
                self.assertIn("下一轮自动重试", f.last_error)

    @patch("app.collectors.xhs_hot_60s.http_client")
    def test_rednote_falls_back_on_quota_or_bad_response(self, factory):
        for primary in (response(API_URL, 429), response(API_URL, code=200, data=[]),
                        response(API_URL, code=500), response(API_URL, code=200, data=[None])):
            with self.subTest(primary=primary):
                factory.return_value = client_with(primary, response(FALLBACK_API_URLS[0], code=200, data=[
                    {"title": "秋日旅行", "rank": 2, "score": "123w", "link": "https://www.xiaohongshu.com/search_result?keyword=秋日旅行"},
                ]))
                items = XhsHot60sCollector().fetch(feed())
                self.assertEqual(items[0].title, "#2 秋日旅行")
                self.assertIn("60s.mizhoubaobei.top", items[0].content_text)
                self.assertEqual(factory.call_args.kwargs["url"], FALLBACK_API_URLS[0])

    @patch("app.collectors.xhs_hot_60s.http_client")
    def test_rednote_primary_success_does_not_call_mirror(self, factory):
        factory.return_value = client_with(response(API_URL, code=200, data=[{"title": "实时话题"}]))
        items = XhsHot60sCollector().fetch(feed())
        self.assertEqual(len(items), 1)
        self.assertEqual(factory.call_count, 1)
        self.assertIn("60s.viki.moe", items[0].content_text)

    @patch("app.collectors.xhs_hot_60s.http_client")
    def test_rednote_all_instances_unavailable_stays_enabled(self, factory):
        factory.return_value = client_with(response(API_URL, 429), httpx.ConnectTimeout("unreachable"))
        f = feed()
        self.assertEqual(run_collector(MagicMock(), XhsHot60sCollector(), f), 0)
        self.assertTrue(f.is_active)
        self.assertEqual(f.error_count, 9)
        self.assertIn("下一轮自动重试", f.last_error)

    @patch("app.collectors.xhs_hot_60s.http_client")
    def test_invalid_responses_are_recorded_as_failures(self, factory):
        factory.return_value = client_with(*[response(url, code=200, data=[]) for url in (API_URL, *FALLBACK_API_URLS)])
        f = feed()
        self.assertEqual(run_collector(MagicMock(), XhsHot60sCollector(), f), 0)
        self.assertEqual(f.error_count, 10)
        self.assertIn("热榜为空或缺少标题", f.last_error)
