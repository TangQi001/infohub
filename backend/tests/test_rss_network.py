import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import httpx
from app.collectors.rss import RssCollector
from app.collectors.base import TransientFetchError, run_collector

URL = "https://example.org/feed.xml"
XML = b'<rss version="2.0"><channel><title>Example</title><item><guid>one</guid><title>Article</title></item></channel></rss>'

def feed():
    return SimpleNamespace(id=1, kind="rss", external_id=URL, title="Example",
                           site_url=None, last_fetched_at=None, last_error=None,
                           error_count=9, is_active=True)

class RssNetworkTests(unittest.TestCase):
    def client(self, effects):
        client = MagicMock()
        client.__enter__.return_value = client
        client.get.side_effect = effects
        return client

    @patch("app.collectors.rss.time.sleep")
    @patch("app.collectors.rss.http_client")
    def test_tls_retry_recovers(self, factory, sleep):
        client = self.client([httpx.ConnectError("SSL EOF"),
                              httpx.Response(200, content=XML, request=httpx.Request("GET", URL))])
        factory.return_value = client
        items = RssCollector().fetch(feed())
        self.assertEqual([i.external_id for i in items], ["one"])
        self.assertEqual(client.get.call_count, 2)
        sleep.assert_called_once_with(0.5)

    @patch("app.collectors.rss.time.sleep")
    @patch("app.collectors.rss.http_client")
    def test_repeated_network_failure_does_not_disable_feed(self, factory, sleep):
        client = self.client([httpx.ConnectError("SSL EOF")] * 3)
        factory.return_value = client
        f = feed()
        self.assertEqual(run_collector(MagicMock(), RssCollector(), f), 0)
        self.assertTrue(f.is_active)
        self.assertEqual(f.error_count, 9)
        self.assertIn("下一轮自动重试", f.last_error)
        self.assertEqual(client.get.call_count, 3)

    @patch("app.collectors.rss.http_client")
    def test_temporary_http_refusal_keeps_feed_enabled(self, factory):
        for status in (429, 503):
            with self.subTest(status=status):
                factory.return_value = self.client([httpx.Response(status, request=httpx.Request("GET", URL))])
                f = feed()
                run_collector(MagicMock(), RssCollector(), f)
                self.assertTrue(f.is_active)
                self.assertEqual(f.error_count, 9)

    @patch("app.collectors.rss.http_client")
    def test_dead_url_still_counts_as_failure(self, factory):
        factory.return_value = self.client([httpx.Response(404, request=httpx.Request("GET", URL))])
        f = feed()
        run_collector(MagicMock(), RssCollector(), f)
        self.assertFalse(f.is_active)
        self.assertEqual(f.error_count, 10)
