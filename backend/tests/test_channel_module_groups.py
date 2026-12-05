from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import channel_modules, routes
from app.api.auth import require_access
from app.db import get_db
from app.models import Base, Entry, Feed, FeedKind, User
from app.services import auth


class ChannelModuleTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        admin = User(username="admin", display_name="Admin", password_hash="", role="admin")
        self.db.add(admin)
        self.db.add(Feed(kind=FeedKind.design, external_id="behance", title="Behance"))
        self.db.commit()
        from app.services import tenancy
        tenancy.migrate(self.db)  # 单人时代的源挂到管理员名下
        self.db.commit()
        admin_id = admin.id
        lookup = patch.object(auth, "user_for_session", side_effect=lambda db, c: db.get(User, admin_id) if c == "s" else None)
        lookup.start()
        self.addCleanup(lookup.stop)
        app = FastAPI()
        for router in (routes.router, channel_modules.router):
            app.include_router(router, prefix="/api", dependencies=[Depends(require_access)])
        app.dependency_overrides[get_db] = lambda: self.db
        self.c = TestClient(app, cookies={auth.COOKIE: "s"})
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def test_design_module_is_seeded_once_and_owns_existing_design_feeds(self):
        mods = self.c.get("/api/channel-modules").json()
        self.assertEqual([(m["name"], m["icon"], m["feed_count"]) for m in mods], [("审美网站", "🎨", 1)])
        self.assertEqual(self.c.delete(f"/api/channel-modules/{mods[0]['id']}").status_code, 204)
        self.assertEqual(self.c.get("/api/channel-modules").json(), [])
        feed = self.c.get("/api/feeds").json()[0]
        self.assertIsNone(feed["module_id"])

    def test_create_add_site_filter_entries_and_move_out(self):
        self.c.get("/api/channel-modules")
        made = self.c.post("/api/channel-modules", json={"name": " 灵感 ", "icon": "💡"})
        self.assertEqual(made.status_code, 201, made.text)
        mid = made.json()["id"]
        self.assertEqual(made.json()["name"], "灵感")
        self.assertEqual(self.c.post("/api/channel-modules", json={"name": "灵感"}).status_code, 409)
        with patch("app.api.routes._initial_feed_fetch"):
            site = self.c.post("/api/feeds", json={"kind": "website", "external_id": "https://example.org/", "module_id": mid, "is_active": False})
            self.assertEqual(site.status_code, 201, site.text)
            self.assertEqual(self.c.post("/api/feeds", json={"kind": "website", "external_id": "https://x.org/", "module_id": 999}).status_code, 404)
        fid = site.json()["id"]
        self.assertEqual(site.json()["module_id"], mid)
        other = self.db.query(Feed).filter(Feed.kind == FeedKind.design).one()
        self.db.add_all([Entry(feed_id=fid, external_id="a", title="in module", published_at=datetime.now(timezone.utc)), Entry(feed_id=other.id, external_id="b", title="design", published_at=datetime.now(timezone.utc))])
        self.db.commit()
        titles = [e["title"] for e in self.c.get("/api/entries", params={"module_id": mid}).json()]
        self.assertEqual(titles, ["in module"])
        counts = {m["name"]: m["feed_count"] for m in self.c.get("/api/channel-modules").json()}
        self.assertEqual(counts, {"审美网站": 1, "灵感": 1})
        renamed = self.c.patch(f"/api/channel-modules/{mid}", json={"name": "灵感库", "icon": ""}).json()
        self.assertEqual((renamed["name"], renamed["icon"]), ("灵感库", "🧩"))
        self.assertIsNone(self.c.patch(f"/api/feeds/{fid}", json={"module_id": 0}).json()["module_id"])
        self.assertEqual(self.c.patch(f"/api/feeds/{fid}", json={"module_id": 999}).status_code, 404)



class XCollectAccountTests(unittest.TestCase):
    def test_x_token_comes_from_x_cookie_only_and_x_is_never_a_publish_target(self):
        import asyncio
        from app.modules.browser import platforms
        from app.services import accounts
        state = {"cookies": [{"name": "auth_token", "value": "abc", "domain": ".x.com"},
                             {"name": "auth_token", "value": "zzz", "domain": ".evil.com"}]}
        self.assertEqual(platforms.x_auth_token(state), "abc")
        self.assertEqual(platforms.x_auth_token({"cookies": [state["cookies"][1]]}), "")
        plat = platforms.get("x")
        self.assertEqual(plat.media, "collect")
        # 2026-12-05：检查会真打开 x.com/home（要浏览器，这里不跑），判定逻辑见 x_verdict。
        self.assertEqual(platforms.x_verdict("https://x.com/home", True)[0], True)
        self.assertEqual(asyncio.run(plat.check({}))[0], False)
        self.assertIn("x", accounts.ALL_PLATFORMS)
        self.assertNotIn("x", accounts.PUBLISH_PLATFORMS)
        self.assertEqual(accounts.platform_media("x"), "collect")


if __name__ == "__main__":
    unittest.main()
