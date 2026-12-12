"""插件（2026-12-06）：开关即时生效、对外开放才让令牌碰、数据插件、老站点升级种子、需求雷达改由 worker 生成。

内存 sqlite，不联网。
Run: python -m unittest discover -s tests -p test_plugins.py -v
"""
import json
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import plugins
from app.api import demand_radar as demand_radar_api, integrations, plugins as plugins_api
from app.api.auth import require_access, router as auth_router
from app.db import get_db
from app.models import AppSetting, Base, Entry, Feed, FeedKind, OpsRequest, PluginState, User
from app.services import api_tokens, auth, demand_radar, runtime_settings


class _Base(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        maker = sessionmaker(self.engine, expire_on_commit=False)
        self.db = maker()

        @contextmanager
        def scope():
            s = maker()
            try:
                yield s
                s.commit()
            except Exception:
                s.rollback()
                raise
            finally:
                s.close()
        self.scope = scope
        for target in ("app.db.session_scope", "app.api.plugins.session_scope", "app.services.demand_radar.session_scope"):
            p = patch(target, scope)
            p.start()
            self.addCleanup(p.stop)
        plugins.invalidate()
        self.addCleanup(plugins.invalidate)
        self.conf = {f.key: f.default for f in runtime_settings.EDITABLE}
        self.conf["ai_model"] = "site/m"
        p = patch.object(runtime_settings, "load", side_effect=lambda *a, **k: self.conf)
        p.start()
        self.addCleanup(p.stop)
        self.ids = {}
        for name, role in (("admin", "admin"), ("alice", "member")):
            u = User(username=name, password_hash=auth.hash_password("password123"), role=role)
            self.db.add(u)
            self.db.commit()
            self.ids[name] = u.id
        lookup = patch.object(auth, "user_for_session",
                              side_effect=lambda db, c: db.get(User, int(c[1:])) if c and c.startswith("u") else None)
        lookup.start()
        self.addCleanup(lookup.stop)
        app = FastAPI()
        app.include_router(auth_router, prefix="/api")
        for r in (plugins_api.router, demand_radar_api.router, integrations.router):
            app.include_router(r, prefix="/api", dependencies=[Depends(require_access), Depends(plugins.gate)])
        app.dependency_overrides[get_db] = lambda: self.db
        self.app = app
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def as_(self, name):
        return TestClient(self.app, cookies={auth.COOKIE: f"u{self.ids[name]}"})

    def token(self, name, scopes):
        r = self.as_(name).post("/api/integrations/api/tokens", json={"name": "t", "scopes": scopes})
        self.assertEqual(r.status_code, 201, r.text)
        return TestClient(self.app, headers={"Authorization": f"Bearer {r.json()['token']}"})


class PluginTests(_Base):
    def test_registry_and_defaults(self):
        reg = plugins.registry()
        for pid in ("daily_report", "pain_radar", "demand_radar", "automations", "tool_topics", "change_reports"):
            self.assertIn(pid, reg)
        self.assertEqual(plugins.owner_of("/api/demand-radar/generate").id, "demand_radar")
        self.assertEqual(plugins.owner_of("/api/reports/{day}").id, "daily_report")
        self.assertIsNone(plugins.owner_of("/api/feeds"))
        self.assertTrue(plugins.enabled("demand_radar"))
        self.assertFalse(plugins.enabled("automations"))   # 要宿主机执行器，新装默认关
        self.assertFalse(plugins.enabled("nope"))

    def test_switch_takes_effect_without_restart(self):
        admin = self.as_("admin")
        self.assertEqual(admin.get("/api/demand-radar").status_code, 200)
        r = admin.put("/api/plugins/demand_radar", json={"enabled": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(admin.get("/api/demand-radar").status_code, 404)
        self.assertNotIn("demand_radar", [p["id"] for p in admin.get("/api/plugins").json()["plugins"]])
        self.assertIn("demand_radar", [p["id"] for p in admin.get("/api/plugins", params={"all": 1}).json()["plugins"]])
        admin.put("/api/plugins/demand_radar", json={"enabled": True})
        self.assertEqual(admin.get("/api/demand-radar").status_code, 200)
        # 普通用户不能开关
        self.assertEqual(self.as_("alice").put("/api/plugins/demand_radar", json={"enabled": False}).status_code, 403)

    def test_worker_job_skips_disabled_plugin(self):
        calls = []
        job = plugins.gated("demand_radar", lambda: calls.append(1))
        job()
        self.as_("admin").put("/api/plugins/demand_radar", json={"enabled": False})
        job()
        self.assertEqual(calls, [1])

    def test_tokens_need_exposure(self):
        bearer = self.token("admin", ["read", "plugins"])
        self.assertEqual(bearer.get("/api/demand-radar").status_code, 404)
        self.assertEqual(bearer.get("/api/plugins").json()["plugins"], [])
        catalog = self.as_("admin").get("/api/integrations/api/catalog").json()
        self.as_("admin").put("/api/plugins/demand_radar", json={"exposed": True})
        self.assertEqual(bearer.get("/api/demand-radar").status_code, 200)
        self.assertEqual([p["id"] for p in bearer.get("/api/plugins").json()["plugins"]], ["demand_radar"])
        self.assertFalse(plugins.hidden_for_tokens("/api/demand-radar"))
        self.assertTrue(plugins.hidden_for_tokens("/api/reports"))
        self.assertIsInstance(catalog["endpoints"], list)

    def test_custom_data_plugin(self):
        admin, alice = self.as_("admin"), self.as_("alice")
        html = "<h1>价格监控</h1><script>parent.postMessage({type:'ready'}, '*')</script>"
        r = admin.post("/api/plugins", json={"id": "price-watch", "name": "价格监控", "level": "user", "html": html})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(admin.post("/api/plugins", json={"id": "demand_radar", "name": "x"}).status_code, 422)
        self.assertEqual(alice.post("/api/plugins", json={"id": "mine", "name": "x"}).status_code, 403)
        # 外部工具（管理员令牌）推数据
        feeder = self.token("admin", ["plugins"])
        pushed = feeder.post("/api/plugins/price-watch/items", json={"items": [
            {"key": "sku-1", "title": "显卡", "data": {"price": 3999}},
            {"key": "sku-2", "title": "硬盘", "data": {"price": 499}}]})
        self.assertEqual(pushed.json(), {"saved": 2})
        feeder.post("/api/plugins/price-watch/items", json={"items": [{"key": "sku-1", "title": "显卡", "data": {"price": 3799}}]})
        self.assertEqual(self.token("alice", ["plugins"]).post(
            "/api/plugins/price-watch/items", json={"items": [{"key": "x"}]}).status_code, 403)
        # 用户看页面和数据
        detail = alice.get("/api/plugins/price-watch").json()
        self.assertEqual(detail["html"], html)
        items = alice.get("/api/plugins/price-watch/items").json()["items"]
        self.assertEqual({i["key"]: i["data"]["price"] for i in items}, {"sku-1": 3799, "sku-2": 499})
        # 触发 → 外部工具领 → 回传
        req = alice.post("/api/plugins/price-watch/trigger", json={"action": "refresh"}).json()
        again = alice.post("/api/plugins/price-watch/trigger", json={"action": "refresh"}).json()
        self.assertEqual(req["id"], again["id"])  # 同一动作还在排队就不重复建
        claimed = feeder.get("/api/plugins/price-watch/requests/next").json()
        self.assertEqual((claimed["id"], claimed["status"]), (req["id"], "running"))
        self.assertEqual(feeder.get("/api/plugins/price-watch/requests/next").status_code, 204)
        feeder.post(f"/api/plugins/requests/{req['id']}/result", json={"ok": True, "result": {"checked": 2}})
        self.assertEqual(alice.get("/api/plugins/price-watch/requests").json()["requests"][0]["status"], "done")
        # 没对外开放：用户自己的令牌也读不到
        self.assertEqual(self.token("alice", ["plugins"]).get("/api/plugins/price-watch/items").status_code, 404)
        # 关掉后谁都看不到；删掉连数据一起清
        admin.put("/api/plugins/price-watch", json={"enabled": False})
        self.assertEqual(alice.get("/api/plugins/price-watch/items").status_code, 404)
        self.assertEqual(admin.delete("/api/plugins/price-watch").status_code, 204)
        self.assertEqual(admin.delete("/api/plugins/demand_radar").status_code, 404)

    def test_admin_level_plugin_hidden_from_members(self):
        self.as_("admin").post("/api/plugins", json={"id": "ops-board", "name": "运维看板"})
        self.assertNotIn("ops-board", [p["id"] for p in self.as_("alice").get("/api/plugins").json()["plugins"]])
        self.assertEqual(self.as_("alice").get("/api/plugins/ops-board/items").status_code, 404)

    def test_seed_keeps_existing_sites_unchanged(self):
        with self.scope() as db:
            plugins.seed(db)  # 新装：什么都不写
            self.assertEqual(db.scalars(select(PluginState)).all(), [])
            db.delete(db.get(AppSetting, plugins.SEEDED_KEY))
            feed = Feed(kind=FeedKind.rss, external_id="https://e.org/f", title="f")
            db.add(feed)
            db.flush()
            db.add(Entry(feed_id=feed.id, external_id="g", title="t", published_at=datetime.now(timezone.utc)))
        plugins.invalidate()
        with self.scope() as db:
            plugins.seed(db)
        plugins.invalidate()
        self.assertTrue(plugins.enabled("automations"))
        self.assertTrue(plugins.state("demand_radar")["exposed"])


class DemandRadarTests(_Base):
    SOURCES = {"101": {"id": "101", "title": "Ask HN: tool for X?", "published_at": "2026-12-01T00:00:00Z", "body": "..."}}

    def test_worker_generates_report_with_configured_model(self):
        self.conf["demand_radar_model"] = "外部Agent/codex"
        raw = demand_radar.RawReport(items=[
            demand_radar.RawItem(title="自动整理发票", audience="自由职业者", demand="每月手工对账", opportunity="邮箱发票自动归档",
                                 validation="找 5 个人试用", source_ids=["101", "999"]),
            demand_radar.RawItem(title="编的", audience="a", demand="b", opportunity="c", validation="d", source_ids=["999"]),
        ])
        seen = {}

        def fake_run(db, agent, prompt, **kw):
            seen.update(kw, prompt=prompt)
            return SimpleNamespace(output=raw)
        admin = self.as_("admin")
        with patch.object(demand_radar, "collect", return_value=self.SOURCES), \
                patch("app.services.agents.registry.run_agent", side_effect=fake_run):
            self.assertEqual(admin.post("/api/demand-radar/generate").status_code, 202)
            demand_radar.run_pending()
        self.assertEqual(seen["spec"], "外部Agent/codex")
        self.assertEqual(seen["purpose"], "demand_radar")
        self.assertIn("Ask HN: tool for X?", seen["prompt"])
        data = admin.get("/api/demand-radar").json()
        self.assertEqual(data["status"], "done")
        self.assertEqual(data["model"], "外部Agent/codex")
        items = data["report"]["items"]
        self.assertEqual([i["title"] for i in items], ["自动整理发票"])
        self.assertEqual(items[0]["sources"][0]["url"], "https://news.ycombinator.com/item?id=101")

    def test_daily_schedule_and_failure(self):
        with patch.object(demand_radar, "collect", side_effect=ValueError("HN 不通")):
            self.assertEqual(demand_radar.run_pending(), "failed")  # 第一次：到点（从没生成过）
        self.assertIsNone(demand_radar.run_pending())               # 刚失败过，一天内不自动重来
        data = self.as_("admin").get("/api/demand-radar").json()
        self.assertEqual(data["status"], "failed")
        self.assertIn("HN 不通", data["error"])
        self.conf["demand_radar_daily"] = False
        with self.scope() as db:
            db.get(OpsRequest, 1).finished_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
        self.assertIsNone(demand_radar.run_pending())


if __name__ == "__main__":
    unittest.main()
