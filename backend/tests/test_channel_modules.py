import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import integrations, preferences, routes, storyboards
from app.api.auth import require_access
from app.db import get_db
from app.models import Base, CreateTaskStatus, Feed, FeedKind, User
from app.services import auth


class ChannelModulesTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        admin = User(username="admin", display_name="Admin", password_hash="", role="admin")
        self.db.add(admin)
        self.db.flush()
        admin_id = admin.id
        self.db.commit()
        session = "test-admin-session"
        lookup = patch.object(auth, "user_for_session", side_effect=lambda db, cookie: db.get(User, admin_id) if cookie == session else None)
        lookup.start()
        self.addCleanup(lookup.stop)
        check = patch("app.services.feed_preview.check_rss")  # 添加 rss 前的校验抓取：测试里不联网
        check.start()
        self.addCleanup(check.stop)
        app = FastAPI()
        for router in (routes.router, integrations.router, preferences.router):
            app.include_router(router, prefix="/api", dependencies=[Depends(require_access)])
        app.dependency_overrides[get_db] = lambda: self.db
        self.admin = TestClient(app, cookies={auth.COOKIE: session})
        self.client = TestClient(app)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.addCleanup(self.admin.close)
        self.addCleanup(self.client.close)

    def make_token(self, scope):
        result = self.admin.post("/api/integrations/api/tokens", json={"name": "test", "scopes": [scope]})
        self.assertEqual(result.status_code, 201, result.text)
        return {"Authorization": "Bearer " + result.json()["token"]}

    def test_channel_token_discovers_lists_and_configures_rss_with_limited_permissions(self):
        headers = self.make_token("channels")
        discovered = {"candidates": [{"kind": "rss", "external_id": "https://example.org/feed.xml",
                                      "title": "Example", "site_url": "https://example.org/"}], "message": "找到 RSS"}
        with patch("app.services.webpages.discovery.discover", return_value=discovered):
            lookup = self.client.post("/api/feeds/discover", headers=headers, json={"url": "https://example.org"})
        self.assertEqual(lookup.json(), discovered)
        with patch("app.api.routes._initial_feed_fetch") as collect:
            created = self.client.post("/api/feeds", headers=headers, json={
                **discovered["candidates"][0], "title": "Example", "folder": " RSS ",
                "is_active": False, "pain_scan": True, "ai_page_enabled": False,
            })
        self.assertEqual(created.status_code, 201, created.text)
        collect.assert_not_called()
        feed = created.json()
        self.assertEqual((feed["folder"], feed["is_active"], feed["pain_scan"]), ("RSS", False, True))
        self.assertEqual(self.client.get("/api/feeds", params={"kind": "rss"}, headers=headers).json(), [feed])
        self.assertEqual(self.client.patch(f"/api/feeds/{feed['id']}", json={"pain_scan": False}, headers=headers).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/feeds/{feed['id']}", headers=headers).status_code, 403)
        self.assertEqual(self.client.post(f"/api/feeds/{feed['id']}/entries", headers=headers, json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/integrations/api/tokens", headers=headers).status_code, 403)
        contract = self.client.get("/api/integrations/api/openapi.json", headers=headers).json()
        self.assertIn("post", contract["paths"]["/api/feeds/discover"])
        self.assertNotIn("/api/preferences", contract["paths"])

    def test_supported_design_sites_and_x_account_formats(self):
        headers = self.make_token("channels")
        options = self.client.get("/api/channels/design-sites", headers=headers).json()
        self.assertIn("behance", {item["id"] for item in options})
        design = self.client.post("/api/feeds", headers=headers, json={"kind": "design", "external_id": "https://www.behance.net/"})
        self.assertEqual(design.status_code, 201, design.text)
        self.assertEqual(design.json()["external_id"], "behance")
        self.assertEqual(self.client.post("/api/feeds", headers=headers, json={"kind": "design", "external_id": "https://example.org"}).status_code, 422)
        existing = Feed(kind=FeedKind.twitter, external_id="@ExistingUser", title="Existing")
        self.db.add(existing)
        self.db.flush()
        # 多用户：源全站共享，「已经添加」指的是我自己已经订了。
        from app.services import tenancy
        tenancy.subscribe(self.db, tenancy.primary_admin_id(self.db), existing)
        self.db.commit()
        duplicate = self.client.post("/api/feeds", headers=headers, json={"kind": "twitter", "external_id": "https://x.com/existinguser"})
        self.assertEqual(duplicate.status_code, 409)
        account = self.client.post("/api/feeds", headers=headers, json={"kind": "twitter", "external_id": "@NewAccount"})
        self.assertEqual(account.status_code, 201, account.text)
        self.assertEqual(account.json()["site_url"], "https://x.com/newaccount")

    def test_personal_tabs_patch_only_the_fields_they_send(self):
        self.assertEqual(self.admin.put("/api/preferences", json={
            "createhub_beatreel_aspect": "9:16", "publish_daily_cap": 4,
        }).status_code, 200)
        changed = self.admin.patch("/api/preferences", json={"createhub_beatreel_aspect": ""})
        self.assertEqual(changed.json(), {"publish_daily_cap": 4})
        self.assertEqual(self.admin.get("/api/preferences").json()["values"], {"publish_daily_cap": 4})

    def test_storyboard_model_uses_the_creative_default_with_personal_and_task_overrides(self):
        body = storyboards.StoryboardIn(attempt=1, topic="Topic", source="Source", rules="", template={})
        for task_model, personal, creative, expected in [
            ("task/model", "personal/model", "creative/model", "task/model"),
            ("", "personal/model", "creative/model", "personal/model"),
            ("", "", "creative/model", "creative/model"),
            ("", "", "", "shared/model"),
        ]:
            with self.subTest(expected=expected):
                task = SimpleNamespace(status=CreateTaskStatus.running, attempts=1, owner_id=1, options=None)
                db = Mock()
                db.get.return_value = task
                prefs = {"ai_model": personal} if personal else {}
                defaults = {"ai_model": "shared/model", "model_createhub_storyboard": creative}
                with (patch.object(storyboards.runtime_settings, "load", return_value=defaults),
                      patch.object(storyboards.user_preferences, "read", return_value=prefs),
                      patch.object(storyboards.createhub, "options_for_task", return_value={"models": {"infohub_write": task_model}}),
                      patch.object(storyboards.desk, "owned_by_member", return_value=False),
                      patch.object(storyboards.video, "write", return_value={"beats": []}) as write):
                    storyboards.write_storyboard(1, body, db)
                self.assertEqual(write.call_args.kwargs["spec"], expected)
