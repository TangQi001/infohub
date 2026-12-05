"""订阅源目录、令牌「完全访问」和 Agent/MCP 工具表的单元测试（2026-12-03）。不连数据库、不联网。"""
import unittest

from app.services import api_tokens, feed_catalog, hub_tools


class CatalogTests(unittest.TestCase):
    def test_catalog_is_bundled_and_searchable(self):
        self.assertGreater(len(feed_catalog.entries()), 5000)
        hit = feed_catalog.search("少数派", limit=3)["items"][0]
        self.assertEqual(hit["feed_url"], "https://sspai.com/feed")

    def test_short_ascii_words_match_whole_words_only(self):
        for item in feed_catalog.search("ai", limit=40)["items"]:
            hay = " ".join([item["title"], *item["tags"], item.get("description") or "", item.get("site") or "",
                            item.get("url") or "", item.get("route") or ""]).lower()
            self.assertRegex(hay, r"(?<![a-z0-9])ai(?![a-z0-9])")

    def test_rsshub_routes_need_their_required_params(self):
        route = "/github/trending/:since/:language/:spoken_language?"
        self.assertEqual(feed_catalog.resolve_route(route, {"since": "daily", "language": "python"}),
                         "/github/trending/daily/python")
        with self.assertRaises(ValueError):
            feed_catalog.resolve_route(route, {"since": "daily"})
        entry = {"type": "rsshub", "route": "/github/activity/:user", "required": ["user"], "example": "/github/activity/DIYgod"}
        # 示例里是别人的用户名，不能当成订阅地址。
        self.assertIsNone(feed_catalog.feed_url(entry, "https://rss.example"))
        self.assertEqual(feed_catalog.feed_url(entry, "https://rss.example/", {"user": "me"}), "https://rss.example/github/activity/me")

    def test_subscribed_matching_ignores_scheme_and_www(self):
        subscribed = feed_catalog.subscribed_urls(["http://www.ruanyifeng.com/blog/atom.xml"])
        entry = {"type": "feed", "url": "https://ruanyifeng.com/blog/atom.xml"}
        self.assertTrue(feed_catalog.public(entry, "", subscribed)["subscribed"])


class TokenScopeTests(unittest.TestCase):
    def test_full_scope_reaches_everything_except_tokens_auth_and_agent(self):
        full = frozenset({"full"})
        self.assertTrue(api_tokens.allows(full, "DELETE", "/api/feeds/{feed_id}"))
        self.assertTrue(api_tokens.allows(full, "PUT", "/api/settings"))
        self.assertFalse(api_tokens.allows(full, "POST", "/api/integrations/api/tokens"))
        self.assertFalse(api_tokens.allows(full, "POST", "/api/agent/chat"))
        self.assertFalse(api_tokens.allows(full, "POST", "/api/auth/users"))

    def test_catalog_routes_follow_read_and_channel_scopes(self):
        read = frozenset({"read"})
        self.assertTrue(api_tokens.allows(read, "GET", "/api/catalog/feeds"))
        self.assertFalse(api_tokens.allows(read, "POST", "/api/catalog/feeds/{entry_id}/subscribe"))
        self.assertTrue(api_tokens.allows(frozenset({"channels"}), "POST", "/api/catalog/feeds/{entry_id}/subscribe"))

    def test_any_token_may_open_the_mcp_endpoint(self):
        self.assertTrue(api_tokens.allows(frozenset({"read"}), "POST", "/api/mcp"))


class HubToolTests(unittest.TestCase):
    def test_read_token_only_sees_read_tools(self):
        names = {t.name for t in hub_tools.visible(frozenset({"read"}))}
        self.assertIn("search_feed_catalog", names)
        self.assertIn("call_api", names)
        self.assertNotIn("subscribe_from_catalog", names)
        self.assertNotIn("delete_feed", names)
        # 网页会话（scopes=None）不再默认全部：还要看用户的能力层级。
        self.assertEqual(len(hub_tools.visible(None, "admin")), len(hub_tools.TOOLS))
        user = {t.name for t in hub_tools.visible(None)}
        self.assertNotIn("list_reports", user)
        self.assertNotIn("list_desk", user)
        creator = {t.name for t in hub_tools.visible(None, "creator")}
        self.assertIn("list_desk", creator)
        self.assertIn("approve_and_publish", creator)
        self.assertNotIn("list_reports", creator)

    def test_call_api_refuses_token_minting_and_recursion(self):
        caller = hub_tools.Caller()
        for path in ("/api/integrations/api/tokens", "/api/mcp", "/api/agent/chat", "/api/auth/login", "/api/../api/x"):
            out = hub_tools.run(caller, "call_api", {"method": "POST", "path": path})
            self.assertIn("error", out, path)
        self.assertFalse(caller.mutated)

    def test_every_tool_schema_is_a_closed_object(self):
        for tool in hub_tools.TOOLS:
            schema = tool.schema()
            self.assertEqual(schema["type"], "object")
            self.assertFalse(schema["additionalProperties"])
            self.assertTrue(set(schema["required"]) <= set(schema["properties"]), tool.name)


if __name__ == "__main__":
    unittest.main()
