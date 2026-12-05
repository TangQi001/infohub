"""Integration regressions. Run only against a disposable PostgreSQL database."""
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from app.main import app
from app.db import engine, init_db, SessionLocal, session_scope
from app.models import Base, AIProvider, AIUsage, AppSetting, User, CreateTask, CreateTaskKind, CreateTaskStatus
from app.services import auth, runtime_settings, assets, vault
from app.services.secret_values import PREFIX, reveal
from app.services.agents.registry import record_usage

class PlatformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "infohub-refactor-db" not in str(engine.url):
            raise unittest.SkipTest("integration tests need the dedicated disposable database (infohub-refactor-db)")
        init_db()

    def setUp(self):
        with engine.begin() as conn:
            names = ", ".join('"' + name + '"' for name in Base.metadata.tables)
            conn.execute(text("TRUNCATE " + names + " RESTART IDENTITY CASCADE"))
        runtime_settings._cache = None
        runtime_settings._cache_at = 0
        self.client = TestClient(app)
        with session_scope() as db:
            self.admin = self.user(db, "admin", "admin")
            self.alice = self.user(db, "alice", "member")
            self.bob = self.user(db, "bob", "member")
            db.flush()
            self.ids = [self.admin.id, self.alice.id, self.bob.id]
            self.cookies = [auth.create_session(db, u) for u in (self.admin, self.alice, self.bob)]
        self.login(1)
        self.base = Path("/tmp/ih-test/uploads")
        self.base.mkdir(parents=True, exist_ok=True)
        # Every test uses unique IDs, so existing files from previous tests cannot become candidates.
        for p in assets.pack_dirs(self.base):
            (p / "meta.json").unlink(missing_ok=True)

    def user(self, db, username, role):
        u = User(username=username, role=role, password_hash=auth.hash_password("test-password"), daily_video_quota=1)
        db.add(u)
        return u

    def login(self, who):
        self.client.cookies.set(auth.COOKIE, self.cookies[who])

    def graph(self, source="source.uploads", count=1):
        types = ["trigger.manual", source, "filter.limit", "generate.video", "review.gate"]
        configs = [{}, {} if source == "source.uploads" else {"folder": {"root": "uploads", "path": ""}},
                   {"count": count}, {}, {"mode": "manual"}]
        return {"nodes": [{"id": "n" + str(i+1), "type": kind, "config": configs[i]} for i, kind in enumerate(types)],
                "edges": [{"from": "n" + str(i+1), "to": "n" + str(i+2)} for i in range(len(types)-1)]}

    def test_encrypted_storage_and_legacy_backfill(self):
        with session_scope() as db:
            db.add(AIProvider(name="test", base_url="https://example.invalid/v1", api_key="provider-secret"))
            runtime_settings.save(db, {"x_search_auth_token": "x-secret"})
        with engine.connect() as conn:
            raw = conn.execute(text("SELECT api_key FROM ai_providers")).scalar_one()
            self.assertTrue(raw.startswith(PREFIX))
            self.assertNotIn("provider-secret", raw)
            raw_setting = conn.execute(text("SELECT value FROM app_settings WHERE key='x_search_auth_token'")).scalar_one()
            self.assertTrue(raw_setting.startswith(PREFIX))
        with session_scope() as db:
            self.assertEqual(db.scalar(select(AIProvider)).api_key, "provider-secret")
            self.assertEqual(runtime_settings.load(db, fresh=True)["x_search_auth_token"], "x-secret")
        with engine.begin() as conn:
            conn.execute(text("UPDATE ai_providers SET api_key='legacy-secret'"))
            conn.execute(text("UPDATE app_settings SET value='legacy-x' WHERE key='x_search_auth_token'"))
            conn.execute(text("INSERT INTO app_settings(key,value) VALUES('ai_api_key','old-model-secret')"))
        init_db()
        with engine.connect() as conn:
            first = conn.execute(text("SELECT api_key FROM ai_providers")).scalar_one()
            self.assertEqual(reveal(first), "legacy-secret")
            self.assertTrue(conn.execute(text("SELECT value FROM app_settings WHERE key='ai_api_key'")).scalar_one().startswith(PREFIX))
        init_db()
        with engine.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT api_key FROM ai_providers")).scalar_one(), first)

    def test_vault_failure_does_not_fall_back_to_defaults(self):
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO app_settings(key,value) VALUES('x_search_auth_token',:v)"), {"v": PREFIX + "corrupt"})
        with session_scope() as db:
            with self.assertRaises(vault.VaultError):
                runtime_settings.load(db, fresh=True)

    def test_identical_random_upload_ids_cannot_cross_owners(self):
        from unittest.mock import patch
        fixed = datetime(2026, 10, 13, 8, tzinfo=timezone.utc)
        ids = []
        with patch("app.api.workbench.datetime") as clock, patch("app.api.workbench.secrets.token_hex", return_value="feedcafe"):
            clock.now.return_value = fixed
            for actor in (1, 2):
                self.login(actor)
                pack = self.client.post("/api/workbench/uploads", json={"title": "private"}).json()
                ids.append(pack["id"])
                self.client.put("/api/workbench/uploads/" + pack["id"] + "/files/a.txt", content="private text")
                self.assertEqual(self.client.post("/api/workbench/uploads/" + pack["id"] + "/video").status_code, 201)
        self.assertNotEqual(ids[0], ids[1])
        with session_scope() as db:
            rows = list(db.execute(select(CreateTask)).scalars())
            self.assertEqual({row.owner_id for row in rows}, {self.ids[1], self.ids[2]})

    def test_secret_storage_marker_is_an_opaque_input(self):
        raw = "vault:v1:literal-provider-key"
        with session_scope() as db:
            db.add(AIProvider(name="opaque", base_url="https://example.invalid/v1", api_key=raw))
            runtime_settings.save(db, {"x_search_auth_token": raw})
        with session_scope() as db:
            self.assertEqual(db.scalar(select(AIProvider)).api_key, raw)
            self.assertEqual(runtime_settings.load(db, fresh=True)["x_search_auth_token"], raw)

    def test_pipeline_ownership_and_no_global_sources(self):
        a = self.client.post("/api/pipelines", json={"name": "Alice", "graph": self.graph()})
        self.assertEqual(a.status_code, 201, a.text)
        aid = a.json()["id"]
        self.login(2)
        b = self.client.post("/api/pipelines", json={"name": "Bob", "graph": self.graph()})
        self.assertEqual(b.status_code, 201, b.text)
        self.assertEqual(len(self.client.get("/api/pipelines").json()), 1)
        self.assertEqual(self.client.patch("/api/pipelines/" + str(aid), json={"name": "stolen"}).status_code, 404)
        self.assertEqual(self.client.post("/api/pipelines", json={"name": "leak", "graph": self.graph("source.folder")}).status_code, 403)
        self.assertEqual(self.client.post("/api/pipelines/draft", json={"description": "read all"}).status_code, 403)
        auto = self.graph()
        auto["nodes"][-1]["config"] = {"mode": "auto"}
        self.assertEqual(self.client.put("/api/pipelines/" + str(b.json()["id"]) + "/graph", json={"graph": auto}).status_code, 403)

    def test_uploads_and_pipeline_task_owner_and_quota(self):
        own = []
        for i in range(2):
            response = self.client.post("/api/workbench/uploads", json={"title": "Alice " + str(i)})
            self.assertEqual(response.status_code, 201, response.text)
            own.append(response.json()["id"])
            self.assertEqual(self.client.put("/api/workbench/uploads/" + own[-1] + "/files/a.txt", content="真实测试素材").status_code, 200)
        self.login(2)
        self.assertEqual(self.client.get("/api/workbench/uploads").json(), [])
        self.assertEqual(self.client.get("/api/workbench/uploads/" + own[0] + "/files/a.txt").status_code, 404)
        self.client.post("/api/workbench/uploads", json={"title": "Bob"})
        self.login(1)
        pipe = self.client.post("/api/pipelines", json={"name": "Alice", "graph": self.graph(count=2)}).json()
        response = self.client.post("/api/pipelines/" + str(pipe["id"]) + "/run")
        self.assertEqual(response.status_code, 201, response.text)
        with session_scope() as db:
            tasks = list(db.execute(select(CreateTask)).scalars())
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks[0].owner_id, self.ids[1])
        self.assertTrue((self.base / "users" / str(self.ids[1]) / own[0]).is_dir())

    def task(self, db, slug, kind=CreateTaskKind.upload, **values):
        task = CreateTask(slug=slug, title=slug, kind=kind, **values)
        db.add(task); db.flush()
        return task

    def test_atomic_claims_and_lease_renewal(self):
        from app.services.createhub import claim_next
        old = datetime.now(timezone.utc) - timedelta(hours=5)
        with session_scope() as db:
            live = self.task(db, "live", status=CreateTaskStatus.running, started_at=old,
                             lease_at=datetime.now(timezone.utc), attempts=1)
            self.task(db, "one"); self.task(db, "two")
        gate = threading.Barrier(2)
        def claim():
            gate.wait()
            with session_scope() as db:
                t = claim_next(db)
                return t.slug if t else None
        with ThreadPoolExecutor(2) as pool:
            claimed = list(pool.map(lambda _: claim(), range(2)))
        self.assertEqual(set(claimed), {"one", "two"})
        with session_scope() as db:
            self.assertEqual(db.get(CreateTask, live.id).status, CreateTaskStatus.running)
        self.login(0)
        beat = self.client.post("/api/createhub/runner/heartbeat", json={"task_id": live.id, "attempt": 1})
        self.assertEqual(beat.status_code, 200, beat.text)
        wrong = self.client.post("/api/createhub/tasks/" + str(live.id) + "/result",
                                 json={"attempt": 0, "video_path": "/some/video.mp4"})
        self.assertEqual(wrong.status_code, 409)

    def test_daily_cap_counts_attempts_not_pending_and_keeps_uploads(self):
        from app.services.createhub import claim_next
        today = auth.today_start_utc().astimezone(auth.TZ).date()
        with session_scope() as db:
            daily = self.task(db, "daily", CreateTaskKind.daily, report_date=today)
            upload = self.task(db, "upload")
            first = claim_next(db, daily_limit=1, today=today)
            self.assertEqual(first.id, daily.id)
        with session_scope() as db:
            self.task(db, "daily-next", CreateTaskKind.daily, report_date=today - timedelta(days=1))
            second = claim_next(db, daily_limit=1, today=today)
            self.assertEqual(second.id, upload.id)

    def test_personal_preferences_and_private_usage(self):
        response = self.client.put("/api/preferences", json={"createhub_beatreel_aspect": "9:16"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.put("/api/preferences", json={"publish_enabled": True}).status_code, 400)
        with session_scope() as db:
            db.add(AIUsage(owner_id=self.ids[1], purpose="test", model="test/m", input_tokens=10, output_tokens=20, cost_usd=0.5))
            db.add(AIUsage(owner_id=self.ids[2], purpose="test", model="test/m", input_tokens=100, output_tokens=200, cost_usd=9))
        usage = self.client.get("/api/ai/usage").json()
        self.assertEqual(len(usage["by_user"]), 1)
        self.assertEqual(usage["by_user"][0]["cost_usd"], 0.5)
        self.login(2)
        self.assertNotIn("createhub_beatreel_aspect", self.client.get("/api/preferences").json()["values"])

    def test_usage_cost_keeps_unknown_distinct_from_zero(self):
        record_usage(purpose="test", model="test/free", owner_id=self.ids[1],
                     usage=SimpleNamespace(input_tokens=1000000, output_tokens=500000), pricing={"input": 2, "output": 4})
        record_usage(purpose="test", model="test/unpriced", owner_id=self.ids[1])
        with session_scope() as db:
            rows = {row.model: row.cost_usd for row in db.execute(select(AIUsage)).scalars()}
        self.assertEqual(rows["test/free"], 4)
        self.assertIsNone(rows["test/unpriced"])

    def test_storyboard_cache_and_task_lease_gate(self):
        from unittest.mock import patch
        with session_scope() as db:
            db.add(AIProvider(name="test", base_url="https://example.invalid/v1", api_key="test-secret", models='["model"]'))
            runtime_settings.save(db, {"ai_model": "test/model"})
            task = self.task(db, "script", status=CreateTaskStatus.running, owner_id=self.ids[1], attempts=1)
        self.login(0)
        body = {"attempt": 1, "topic": "topic", "source": "real source", "rules": "",
                "template": {"id": "test", "sample": {"beats": [{"role": "hook", "text": "sample"}]}}, "images": []}
        result = {"title": "test", "titleShort": "test", "desc": "test", "tags": [],
                  "beats": [{"role": "hook", "text": "这是一份真实测试素材", "visual": {"source": "auto"}}]}
        with patch("app.services.agents.video.write", return_value=result) as writer:
            first = self.client.post("/api/createhub/tasks/" + str(task.id) + "/storyboard", json=body)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertFalse(first.json()["cached"])
            second = self.client.post("/api/createhub/tasks/" + str(task.id) + "/storyboard", json=body)
            self.assertTrue(second.json()["cached"])
            self.assertEqual(writer.call_count, 1)
            self.assertEqual(writer.call_args.kwargs["owner_id"], self.ids[1])
            bad = self.client.post("/api/createhub/tasks/" + str(task.id) + "/storyboard", json={**body, "attempt": 0})
            self.assertEqual(bad.status_code, 409)
        self.login(1)
        self.assertEqual(self.client.post("/api/createhub/tasks/" + str(task.id) + "/storyboard", json=body).status_code, 403)

    def test_personal_publishing_cannot_relax_global_limits(self):
        from app.services import user_preferences
        response = self.client.put("/api/preferences", json={"publish_window": "09:00-20:00",
             "publish_min_gap_minutes": 5, "publish_daily_cap": 99})
        self.assertEqual(response.status_code, 200, response.text)
        with session_scope() as db:
            conf = user_preferences.publishing(db, {"publish_min_gap_minutes": 30, "publish_daily_cap": 3}, self.ids[1])
            self.assertEqual(conf["publish_min_gap_minutes"], 30)
            self.assertEqual(conf["publish_daily_cap"], 3)
        self.assertEqual(self.client.put("/api/preferences", json={"publish_private": False}).status_code, 400)
        self.assertEqual(self.client.put("/api/preferences", json={"publish_window": "99:99-88:88"}).status_code, 400)
        self.assertEqual(self.client.put("/api/preferences", json={"publish_daily_cap": 0}).status_code, 200)

    def test_member_models_are_administrator_controlled(self):
        graph = self.graph()
        graph["nodes"][3]["config"]["beatreel_llm"] = "arbitrary-model"
        response = self.client.post("/api/pipelines", json={"name": "override", "graph": graph})
        self.assertEqual(response.status_code, 403, response.text)

    def test_video_legacy_compatibility_and_user_paths(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            flat = root / "sample" / "sample.mp4"
            flat.parent.mkdir(); flat.write_bytes(b"legacy")
            self.assertEqual(assets.video_path(root, "sample", 2), flat)
            own = assets.owner_root(root, 2) / "sample" / "sample.mp4"
            own.parent.mkdir(parents=True); own.write_bytes(b"new")
            self.assertEqual(assets.video_path(root, "sample", 2), own)
            with self.assertRaises(ValueError):
                assets.video_path(root, "../escape", 2)

if __name__ == "__main__":
    unittest.main()
