"""多用户订阅网站（2026-12-05）：阅读侧隔离、套餐限额、会员与兑换码、注册、令牌与 MCP 边界、老数据迁移。

全在内存 sqlite 里跑，不碰任何真实数据。
Run: python -m unittest discover -s tests -p test_multitenant.py -v
"""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import billing as billing_api, catalog, channel_modules, desk, integrations, mcp, routes
from app.api import preferences as preferences_api, setup as setup_api
from app.api.auth import require_access, router as auth_router
from app.db import get_db
from app.models import (
    AppSetting, Base, ChannelModule, Entry, EntryState, Feed, FeedKind, FeedSubscription, Folder, Membership, User,
)
from app.services import api_tokens, auth, billing, runtime_settings, tenancy

APP_UA = "Mozilla/5.0 (Linux; Android 14) InfoHubAndroid/1.1.0"


class Base_(unittest.TestCase):
    overrides: dict = {}

    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.conf = {f.key: f.default for f in runtime_settings.EDITABLE}
        self.conf.update({"plan_free_max_feeds": 3, "plan_free_ai_daily": 2, "translate_provider": "google",
                          "translate_target_lang": "zh-CN", **self.overrides})
        p = patch.object(runtime_settings, "load", side_effect=lambda *a, **k: self.conf)
        p.start()
        self.addCleanup(p.stop)
        self.users: dict[str, int] = {}
        self.admin = self.user("admin", role="admin")
        self.alice = self.user("alice")
        self.bob = self.user("bob")
        lookup = patch.object(auth, "user_for_session",
                              side_effect=lambda db, c: db.get(User, int(c[1:])) if c and c.startswith("u") else None)
        lookup.start()
        self.addCleanup(lookup.stop)
        fetch = patch("app.api.routes._initial_feed_fetch")
        fetch.start()
        self.addCleanup(fetch.stop)
        # 添加 rss 前的校验抓取（services/feed_preview.check_rss）：测试里不联网。
        check = patch("app.services.feed_preview.check_rss")
        check.start()
        self.addCleanup(check.stop)
        app = FastAPI()
        app.include_router(auth_router, prefix="/api")
        for r in (routes.router, channel_modules.router, integrations.router, billing_api.router, desk.router,
                  mcp.router, catalog.router, setup_api.router, preferences_api.router):
            app.include_router(r, prefix="/api", dependencies=[Depends(require_access)])
        app.dependency_overrides[get_db] = lambda: self.db
        self.app = app
        self.anon = TestClient(app)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def user(self, name, role="member") -> int:
        u = User(username=name, password_hash=auth.hash_password("password123"), role=role)
        self.db.add(u)
        self.db.commit()
        self.users[name] = u.id
        return u.id

    def as_(self, uid, ua=None) -> TestClient:
        headers = {"User-Agent": ua} if ua else {}
        return TestClient(self.app, cookies={auth.COOKIE: f"u{uid}"}, headers=headers)

    def add_rss(self, client, url="https://example.org/feed.xml", **extra):
        return client.post("/api/feeds", json={"kind": "rss", "external_id": url, **extra})

    def entries_for(self, feed_id, n=3):
        now = datetime.now(timezone.utc)
        rows = [Entry(feed_id=feed_id, external_id=f"e{feed_id}-{i}", title=f"Post {i}", published_at=now - timedelta(minutes=i))
                for i in range(n)]
        self.db.add_all(rows)
        self.db.commit()
        return rows


class ReaderIsolationTests(Base_):
    def test_shared_feed_per_user_subscription_folders_and_read_state(self):
        a, b = self.as_(self.alice), self.as_(self.bob)
        ra = self.add_rss(a, folder="科技", title="A 的名字")
        self.assertEqual(ra.status_code, 201, ra.text)
        rb = self.add_rss(b, folder="阅读")
        self.assertEqual(rb.status_code, 201, rb.text)
        # 同一个源只有一行，两个人各一份订阅。
        self.assertEqual(self.db.scalar(select(func.count(Feed.id))), 1)
        self.assertEqual(ra.json()["id"], rb.json()["id"])
        fid = ra.json()["id"]
        self.assertEqual(self.add_rss(a).status_code, 409)
        self.assertEqual(a.get("/api/feeds").json()[0]["folder"], "科技")
        self.assertEqual(b.get("/api/feeds").json()[0]["folder"], "阅读")
        self.assertEqual(a.get("/api/feeds").json()[0]["title"], "A 的名字")
        self.assertNotEqual(b.get("/api/feeds").json()[0]["title"], "A 的名字")
        self.assertEqual([f["name"] for f in a.get("/api/folders").json()], ["科技"])
        self.assertEqual([f["name"] for f in b.get("/api/folders").json()], ["阅读"])

        rows = self.entries_for(fid)
        self.assertEqual(a.post("/api/entries/mark-all-read", json={}).json(), {"updated": 3})
        self.assertEqual(a.get("/api/entries/stats").json(), {"total": 3, "unread": 0})
        self.assertEqual(b.get("/api/entries/stats").json(), {"total": 3, "unread": 3})
        star = b.patch(f"/api/entries/{rows[0].id}", json={"is_starred": True})
        self.assertTrue(star.json()["is_starred"])
        self.assertEqual(len(b.get("/api/entries", params={"starred_only": True}).json()), 1)
        self.assertEqual(a.get("/api/entries", params={"starred_only": True}).json(), [])
        self.assertEqual(b.get("/api/feeds").json()[0]["unread"], 3)
        self.assertEqual(a.get("/api/feeds").json()[0]["unread"], 0)

        # 改分组名只动自己的。
        folder_id = a.get("/api/folders").json()[0]["id"]
        self.assertEqual(b.patch(f"/api/folders/{folder_id}", json={"name": "偷改"}).status_code, 404)
        self.assertEqual(a.patch(f"/api/folders/{folder_id}", json={"name": "新闻"}).status_code, 200)
        self.assertEqual(a.get("/api/feeds").json()[0]["folder"], "新闻")
        self.assertEqual(b.get("/api/feeds").json()[0]["folder"], "阅读")

        # 退订：别人还订着就留源；最后一个人退了源才删。
        self.assertEqual(a.delete(f"/api/feeds/{fid}").status_code, 204)
        self.assertIsNotNone(self.db.get(Feed, fid))
        self.assertEqual(a.get("/api/entries").json(), [])
        self.assertEqual(a.get(f"/api/entries/{rows[0].id}").status_code, 404)
        self.assertEqual(len(b.get("/api/entries").json()), 3)
        self.assertEqual(b.delete(f"/api/feeds/{fid}").status_code, 204)
        self.db.expire_all()
        self.assertIsNone(self.db.get(Feed, fid))

    def test_entries_of_unsubscribed_feeds_are_invisible(self):
        a, b = self.as_(self.alice), self.as_(self.bob)
        fid = self.add_rss(a).json()["id"]
        row = self.entries_for(fid, 1)[0]
        for method, path in (("GET", f"/api/entries/{row.id}"), ("PATCH", f"/api/entries/{row.id}"),
                             ("POST", f"/api/entries/{row.id}/summarize"), ("GET", f"/api/feeds/{fid}"),
                             ("GET", f"/api/feeds/{fid}/entries"), ("PATCH", f"/api/feeds/{fid}")):
            self.assertEqual(b.request(method, path, json={}).status_code, 404, path)
        self.assertEqual(b.post("/api/entries/mark-read", json={"ids": [row.id]}).json(), {"updated": 0})
        self.assertIsNone(self.db.get(EntryState, (self.bob, row.id)))

    def test_modules_are_per_user(self):
        a, b = self.as_(self.alice), self.as_(self.bob)
        made = a.post("/api/channel-modules", json={"name": "灵感"})
        self.assertEqual(made.status_code, 201, made.text)
        self.assertEqual(b.post("/api/channel-modules", json={"name": "灵感"}).status_code, 201)
        self.assertEqual(b.patch(f"/api/channel-modules/{made.json()['id']}", json={"name": "x"}).status_code, 404)
        self.assertEqual(self.add_rss(b, module_id=made.json()["id"]).status_code, 404)
        names = sorted(m["name"] for m in a.get("/api/channel-modules").json())
        # 没订审美站点的新用户不会自动多出一个空的「审美网站」模块
        self.assertEqual(names, ["灵感"])

    def test_member_star_does_not_trigger_admin_pipelines(self):
        a = self.as_(self.alice)
        fid = self.add_rss(a).json()["id"]
        row = self.entries_for(fid, 1)[0]
        with patch("app.api.routes.createhub.enqueue_material") as enqueue, patch("app.api.routes._record_flow_event") as flow:
            self.assertEqual(a.patch(f"/api/entries/{row.id}", json={"is_starred": True}).status_code, 200)
        enqueue.assert_not_called()
        flow.assert_not_called()


class PlanLimitTests(Base_):
    def test_free_user_limits_kinds_and_background_ai(self):
        a = self.as_(self.alice)
        for i in range(3):
            self.assertEqual(self.add_rss(a, url=f"https://example.org/{i}.xml").status_code, 201)
        over = self.add_rss(a, url="https://example.org/4.xml")
        self.assertEqual(over.status_code, 422)
        self.assertIn("上限", over.json()["detail"])
        self.assertEqual(a.post("/api/feeds", json={"kind": "x_search", "external_id": "ai tools"}).status_code, 402)
        self.assertEqual(a.post("/api/feeds", json={"kind": "telegram", "external_id": "chan"}).status_code, 403)
        fid = a.get("/api/feeds").json()[0]["id"]
        self.assertEqual(a.patch(f"/api/feeds/{fid}", json={"pain_scan": True}).status_code, 402)
        # 免费用户订的社区源默认不开后台痛点扫描。
        self.db.query(FeedSubscription).filter(FeedSubscription.user_id == self.alice).delete()
        self.db.commit()
        r = a.post("/api/feeds", json={"kind": "reddit", "external_id": "SideProject"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertFalse(r.json()["pain_scan"])
        self.assertFalse(self.db.get(Feed, r.json()["id"]).pain_scan)

    def test_manual_ai_daily_cap(self):
        a = self.as_(self.alice)
        fid = self.add_rss(a).json()["id"]
        rows = self.entries_for(fid, 3)
        with patch("app.api.routes.summarise", return_value="摘要"):
            self.assertEqual(a.post(f"/api/entries/{rows[0].id}/summarize").status_code, 200)
            self.assertEqual(a.post(f"/api/entries/{rows[0].id}/summarize").status_code, 200)  # 缓存不算
            self.assertEqual(a.post(f"/api/entries/{rows[1].id}/summarize").status_code, 200)
            self.assertEqual(a.post(f"/api/entries/{rows[2].id}/summarize").status_code, 429)
        self.assertEqual(billing.usage_today(self.db, self.alice)["summary"], 2)


class AccessAndBillingTests(Base_):
    def test_admin_routes_creator_routes_and_redeem(self):
        a = self.as_(self.alice)
        self.assertEqual(a.get("/api/feeds").status_code, 200)
        self.assertEqual(a.get("/api/reports").status_code, 403)
        self.assertEqual(a.get("/api/settings").status_code, 403)
        self.assertEqual(a.get("/api/desk").status_code, 402)
        self.assertEqual(a.post("/api/billing/codes", json={"count": 1, "days": 30}).status_code, 403)
        admin = self.as_(self.admin)
        made = admin.post("/api/billing/codes", json={"count": 2, "days": 30, "batch": "test"})
        self.assertEqual(made.status_code, 201, made.text)
        code, other = made.json()["codes"]
        self.assertEqual(a.post("/api/billing/redeem", json={"code": "AAAA-BBBB-CCCC-DDDD"}).status_code, 400)
        me = a.post("/api/billing/redeem", json={"code": code.lower()})
        self.assertEqual(me.status_code, 200, me.text)
        self.assertEqual(me.json()["plan"], "creator")
        self.assertEqual(a.post("/api/billing/redeem", json={"code": code}).status_code, 409)
        self.assertEqual(self.as_(self.bob).post("/api/billing/redeem", json={"code": code}).status_code, 409)
        self.assertEqual(self.as_(self.alice).get("/api/desk").status_code, 200)
        self.assertEqual(self.as_(self.alice).get("/api/reports").status_code, 403)
        info = self.as_(self.alice).get("/api/auth/me").json()
        self.assertTrue(info["creator"])
        self.assertFalse(info["is_admin"])
        # 第二个码续费：从原到期时间往后加。
        first = billing.active_until(self.db, self.alice)
        a.post("/api/billing/redeem", json={"code": other})
        self.db.expire_all()
        self.assertAlmostEqual((billing.active_until(self.db, self.alice) - first).days, 30, delta=1)
        # 过期了回到 402。
        m = self.db.get(Membership, self.alice)
        m.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.db.commit()
        self.assertEqual(self.as_(self.alice).get("/api/desk").status_code, 402)

    def test_extend_is_idempotent_per_ref_and_grant(self):
        billing.extend(self.db, self.bob, days=10, kind="payment", ref="order-1")
        billing.extend(self.db, self.bob, days=10, kind="payment", ref="order-1")
        self.db.commit()
        left = billing.active_until(self.db, self.bob) - datetime.now(timezone.utc)
        self.assertAlmostEqual(left.days, 9, delta=1)
        admin = self.as_(self.admin)
        out = admin.post("/api/billing/grant", json={"user_id": self.bob, "days": -30}).json()
        self.assertEqual(out["plan"], "free")
        users = {u["username"]: u for u in admin.get("/api/auth/users").json()["users"]}
        self.assertEqual(users["bob"]["plan"], "free")


class SignupTests(Base_):
    def test_open_invite_closed(self):
        self.conf["signup_mode"] = "open"  # 新装默认是 closed
        r = self.anon.post("/api/auth/register", json={"username": "carol", "password": "password123", "email": "c@example.org"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["plan"], "free")
        self.assertIn(auth.COOKIE, r.cookies)
        self.assertEqual(self.anon.post("/api/auth/register", json={"username": "Carol", "password": "password123"}).status_code, 409)
        self.assertEqual(self.anon.post("/api/auth/register", json={"username": "dave", "password": "short"}).status_code, 400)

        self.conf["signup_mode"] = "invite"
        self.conf["signup_invite_code"] = "letmein"
        self.assertEqual(self.anon.get("/api/auth/signup-info").json(), {"mode": "invite"})
        self.assertEqual(self.anon.post("/api/auth/register", json={"username": "erin", "password": "password123"}).status_code, 403)
        self.assertEqual(self.anon.post("/api/auth/register", json={"username": "erin", "password": "password123", "code": "letmein"}).status_code, 201)
        code = billing.generate_codes(self.db, count=1, days=7)[0]
        self.db.commit()
        made = self.anon.post("/api/auth/register", json={"username": "fay", "password": "password123", "code": code})
        self.assertEqual(made.status_code, 201, made.text)
        self.assertEqual(made.json()["plan"], "creator")

        self.conf["signup_mode"] = "closed"
        self.assertEqual(self.anon.post("/api/auth/register", json={"username": "gus", "password": "password123"}).status_code, 403)


class TokenAndMcpTests(Base_):
    def test_member_tokens_work_from_web_and_never_reach_admin_routes(self):
        web = self.as_(self.alice)
        # 普通用户在网页端也可以自助生成令牌，但权限始终受账号层级约束（碰不到管理员接口）。
        made = web.post("/api/integrations/api/tokens", json={"name": "web-agent", "scopes": ["full"]})
        self.assertEqual(made.status_code, 201, made.text)
        headers = {"Authorization": "Bearer " + made.json()["token"]}
        self.assertEqual(self.anon.get("/api/feeds", headers=headers).status_code, 200)
        self.assertEqual(self.anon.get("/api/settings", headers=headers).status_code, 403)
        self.assertEqual(self.anon.get("/api/reports", headers=headers).status_code, 403)
        self.assertEqual(self.anon.get("/api/desk", headers=headers).status_code, 402)
        self.assertEqual(self.anon.get("/api/integrations/api/tokens", headers=headers).status_code, 403)
        cat = self.anon.get("/api/integrations/api/catalog", headers=headers).json()
        paths = {e["path"] for e in cat["endpoints"]}
        self.assertIn("/api/feeds", paths)
        self.assertNotIn("/api/settings", paths)
        self.assertNotIn("/api/desk", paths)
        tools = {t["name"] for t in self.anon.get("/api/integrations/api/mcp-tools", headers=headers).json()["tools"]}
        self.assertIn("list_feeds", tools)
        self.assertNotIn("list_reports", tools)
        self.assertNotIn("list_desk", tools)
        # MCP 只认令牌：普通用户的网页会话打不开。
        init = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        self.assertEqual(web.post("/api/mcp", json=init).status_code, 403)
        listed = self.anon.post("/api/mcp", json=init, headers=headers)
        self.assertEqual(listed.status_code, 200, listed.text)
        names = {t["name"] for t in listed.json()["result"]["tools"]}
        self.assertIn("list_entries", names)
        self.assertNotIn("approve_and_publish", names)
        # read_all 与 write_safe 权限档对普通用户同样生效且只读/安全隔离。
        ro = web.post("/api/integrations/api/tokens", json={"name": "ro", "scopes": ["read_all"]})
        self.assertEqual(ro.status_code, 201)
        ro_h = {"Authorization": "Bearer " + ro.json()["token"]}
        self.assertEqual(self.anon.get("/api/preferences", headers=ro_h).status_code, 200)
        self.assertEqual(self.anon.patch("/api/preferences", headers=ro_h, json={}).status_code, 403)
        self.assertEqual(self.anon.get("/api/settings", headers=ro_h).status_code, 403)
        ws = web.post("/api/integrations/api/tokens", json={"name": "ws", "scopes": ["write_safe"]})
        self.assertEqual(ws.status_code, 201)
        ws_h = {"Authorization": "Bearer " + ws.json()["token"]}
        self.assertEqual(self.anon.get("/api/preferences", headers=ws_h).status_code, 200)
        self.assertEqual(self.anon.delete("/api/feeds/1", headers=ws_h).status_code, 403)

    def test_admin_tokens_still_work_from_web(self):
        made = self.as_(self.admin).post("/api/integrations/api/tokens", json={"name": "x", "scopes": ["full"]})
        self.assertEqual(made.status_code, 201)
        headers = {"Authorization": "Bearer " + made.json()["token"]}
        self.assertNotEqual(self.anon.get("/api/reports", headers=headers).status_code, 403)


class SetupStatusTests(Base_):
    def test_admin_sees_checklist_members_do_not(self):
        r = self.as_(self.admin).get("/api/setup/status")
        self.assertEqual(r.status_code, 200, r.text)
        ids = {i["id"] for i in r.json()["items"]}
        self.assertTrue({"ai", "signup", "worker", "feeds"} <= ids)
        ai = next(i for i in r.json()["items"] if i["id"] == "ai")
        self.assertEqual(ai["status"], "todo")
        self.assertEqual(self.as_(self.alice).get("/api/setup/status").status_code, 403)


class MigrationTests(unittest.TestCase):
    def test_single_user_data_moves_to_admin(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        db = Session(engine, expire_on_commit=False)
        admin = User(username="boss", password_hash="x", role="admin")
        db.add(admin)
        db.add(Folder(name="科技", sort_order=1))
        db.add(ChannelModule(name="审美网站", icon="🎨"))
        db.add(AppSetting(key="channel_modules_seeded", value="1"))
        feeds = [Feed(kind=FeedKind.rss, external_id=f"https://e.org/{i}", title=f"F{i}", folder="科技" if i else None,
                      sort_order=i, is_favorite=i == 1, icon_url="🔥" if i == 2 else None, pain_scan=i == 2)
                 for i in range(3)]
        db.add_all(feeds)
        db.add(Feed(kind=FeedKind.rss, external_id="__seeded__", title="marker", is_active=False))
        db.flush()
        now = datetime.now(timezone.utc)
        db.add_all([
            Entry(feed_id=feeds[0].id, external_id="r", title="read", published_at=now, is_read=True),
            Entry(feed_id=feeds[1].id, external_id="s", title="star", published_at=now, is_starred=True),
            Entry(feed_id=feeds[2].id, external_id="n", title="new", published_at=now),
        ])
        db.commit()

        self.assertEqual(tenancy.migrate(db), {"subscriptions": 3, "states": 2})
        db.commit()
        self.assertIsNone(tenancy.migrate(db))  # 只跑一次
        subs = {s.feed_id: s for s in db.scalars(select(FeedSubscription))}
        self.assertEqual(len(subs), 3)
        self.assertTrue(subs[feeds[1].id].is_favorite)
        self.assertEqual(subs[feeds[2].id].icon, "🔥")
        self.assertTrue(subs[feeds[2].id].pain_scan)
        self.assertEqual(subs[feeds[1].id].folder, "科技")
        self.assertEqual(db.scalar(select(Folder.owner_id)), admin.id)
        self.assertEqual(db.scalar(select(ChannelModule.owner_id)), admin.id)
        self.assertIsNotNone(db.get(AppSetting, f"channel_modules_seeded:{admin.id}"))
        states = {s.entry_id: (s.is_read, s.is_starred) for s in db.scalars(select(EntryState))}
        self.assertEqual(sorted(states.values()), [(False, True), (True, False)])
        db.close()
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
