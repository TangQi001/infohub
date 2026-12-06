"""外部 Agent（2026-12-06）：AI 调用变成 ai_jobs 任务，由用户自己机器上的执行器领取、回传。

内存 sqlite，不联网、不调任何真实模型。
Run: python -m unittest discover -s tests -p test_ai_jobs.py -v
"""
import json
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from pydantic_ai import Agent, PromptedOutput
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.api import ai_jobs as ai_jobs_api, integrations, preferences as preferences_api, routes
from app.api.auth import require_access, router as auth_router
from app.db import get_db
from app.models import AIJob, AIProvider, AIRunner, AIUsage, Base, User
from app.services import ai_jobs, api_tokens, auth, llm, runtime_settings, user_preferences
from app.services.agents import registry


class Answer(BaseModel):
    city: str
    score: int


class AIJobsTests(unittest.TestCase):
    def setUp(self):
        # 文件 sqlite：执行器（请求线程）和 run_agent（后台线程）各用各的连接，和线上一样并发。
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = create_engine(f"sqlite:///{tmp.name}/t.db", connect_args={"check_same_thread": False, "timeout": 15})
        Base.metadata.create_all(self.engine)
        maker = sessionmaker(self.engine, expire_on_commit=False)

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

        for target in ("app.services.ai_jobs.session_scope", "app.api.ai_jobs.session_scope",
                       "app.services.agents.registry.session_scope", "app.services.llm.session_scope"):
            p = patch(target, scope)
            p.start()
            self.addCleanup(p.stop)
        self.scope = scope
        with scope() as db:
            for name, role in (("admin", "admin"), ("alice", "member"), ("bob", "member")):
                db.add(User(username=name, password_hash=auth.hash_password("password123"), role=role))
            db.add(AIProvider(name="外部Agent", base_url="", api_key="", api_style="external", models='["codex"]'))
        with scope() as db:
            self.ids = {u.username: u.id for u in db.scalars(select(User))}
        conf = {f.key: f.default for f in runtime_settings.EDITABLE}
        conf["ai_model"] = "外部Agent/codex"
        p = patch.object(runtime_settings, "load", side_effect=lambda *a, **k: conf)
        p.start()
        self.addCleanup(p.stop)
        lookup = patch.object(auth, "user_for_session",
                              side_effect=lambda db, c: db.get(User, int(c[1:])) if c and c.startswith("u") else None)
        lookup.start()
        self.addCleanup(lookup.stop)
        app = FastAPI()
        app.include_router(auth_router, prefix="/api")
        for r in (ai_jobs_api.router, integrations.router, preferences_api.router, routes.router):
            app.include_router(r, prefix="/api", dependencies=[Depends(require_access)])

        def db_dep():
            with scope() as s:
                yield s
        app.dependency_overrides[get_db] = db_dep
        self.app = app
        self.addCleanup(self.engine.dispose)

    def as_(self, name: str) -> TestClient:
        return TestClient(self.app, cookies={auth.COOKIE: f"u{self.ids[name]}"})

    def heartbeat(self, name: str, kinds="codex"):
        r = self.as_(name).get("/api/ai/jobs/next", params={"wait": 0, "kinds": kinds, "runner": f"{name}-pc"})
        self.assertIn(r.status_code, (200, 204))
        return r

    def run_bg(self, fn):
        box: dict = {}

        def go():
            try:
                box["value"] = fn()
            except Exception as exc:  # noqa: BLE001
                box["error"] = exc
        t = threading.Thread(target=go)
        t.start()
        return t, box

    def claim(self, name: str, kinds="codex", tries=40):
        for _ in range(tries):
            r = self.as_(name).get("/api/ai/jobs/next", params={"wait": 0, "kinds": kinds, "runner": f"{name}-pc"})
            if r.status_code == 200:
                return r.json()
            time.sleep(0.1)
        self.fail(f"{name} 没领到任务")

    # ------------------------------------------------------------------
    def test_structured_output_round_trip_with_retry(self):
        self.heartbeat("admin")
        agent = Agent(instructions="评一个城市", output_type=PromptedOutput(Answer), output_retries=2)

        def call():
            with self.scope() as db:
                return registry.run_agent(db, agent, "杭州", spec="外部Agent/codex", purpose="report").output
        t, box = self.run_bg(call)
        job = self.claim("admin")
        self.assertIn("杭州", job["prompt"])
        self.assertIn("score", json.dumps(job["output_schema"]))
        self.assertIn("评一个城市", job["instructions"])
        # 第一次交个不合格的，pydantic_ai 会带着错误再发一个任务
        self.assertEqual(self.as_("admin").post(f"/api/ai/jobs/{job['id']}/result",
                                                json={"output": {"city": "杭州", "score": "高"}}).status_code, 200)
        retry = self.claim("admin")
        self.assertIn("不合格", retry["prompt"])
        self.as_("admin").post(f"/api/ai/jobs/{retry['id']}/result", json={"output": {"city": "杭州", "score": 9}})
        t.join(10)
        self.assertNotIn("error", box)
        self.assertEqual(box["value"], Answer(city="杭州", score=9))
        with self.scope() as db:
            usage = db.scalars(select(AIUsage)).all()
            self.assertEqual([(u.purpose, u.ok) for u in usage], [("report", True)])

    def test_offline_runner_fails_fast(self):
        started = time.monotonic()
        with self.scope() as db, self.assertRaises(registry.ModelUnavailable) as ctx:
            registry.run_agent(db, Agent(), "hi", spec="外部Agent/codex", purpose="summary")
        self.assertIn("不在线", str(ctx.exception))
        self.assertLess(time.monotonic() - started, 2)
        # 只有普通用户的执行器在线也不算：全站任务只给管理员的执行器
        self.heartbeat("alice")
        with self.scope() as db, self.assertRaises(registry.ModelUnavailable):
            registry.run_agent(db, Agent(), "hi", spec="外部Agent/codex", purpose="summary")
        # 类型对不上也不算
        self.heartbeat("admin", kinds="claude")
        with self.scope() as db, self.assertRaises(registry.ModelUnavailable):
            registry.run_agent(db, Agent(), "hi", spec="外部Agent/codex", purpose="summary")

    def test_own_agent_jobs_only_reach_their_owner(self):
        alice = self.as_("alice")
        self.assertEqual(alice.patch("/api/preferences", json={"ai_backend": "my_agent", "ai_agent_kind": "claude"}).status_code, 200)
        self.heartbeat("alice", kinds="claude")
        self.heartbeat("bob", kinds="claude,codex")
        self.heartbeat("admin", kinds="any")

        def call():
            return llm.chat([{"role": "user", "content": "总结一下"}], {"ai_model": ""}, purpose="summary",
                            owner_id=self.ids["alice"])
        t, box = self.run_bg(call)
        time.sleep(0.3)
        for other in ("bob", "admin"):
            self.assertEqual(self.as_(other).get("/api/ai/jobs/next", params={"wait": 0, "kinds": "any"}).status_code, 204)
        job = self.claim("alice", kinds="claude")
        self.assertFalse(job.get("site"))
        self.assertEqual(self.as_("bob").post(f"/api/ai/jobs/{job['id']}/result", json={"text": "偷答"}).status_code, 404)
        alice.post(f"/api/ai/jobs/{job['id']}/result", json={"text": "三条要点"})
        t.join(10)
        self.assertEqual(box.get("value"), "三条要点")
        with self.scope() as db:
            row = db.scalars(select(AIUsage)).one()
            self.assertEqual((row.owner_id, row.model), (self.ids["alice"], "我的Agent/claude"))
        listing = alice.get("/api/ai/jobs").json()
        self.assertEqual(listing["backend"], "my_agent")
        self.assertEqual(listing["runners"][0]["name"], "alice-pc")
        self.assertEqual(listing["jobs"][0]["status"], "done")
        # 试连永远测站点供应商，不走个人 Agent
        self.assertIn("test", registry.NO_EXTERNAL)

    def test_failure_and_lease_requeue(self):
        self.heartbeat("admin")

        def call():
            with self.scope() as db:
                return registry.run_agent(db, Agent(), "hi", spec="外部Agent/codex", purpose="pain")
        t, box = self.run_bg(call)
        job = self.claim("admin")
        # 租约过期 → 放回去，别的执行器能再领
        with self.scope() as db:
            db.get(AIJob, job["id"]).lease_at = datetime.now(timezone.utc) - timedelta(hours=1)
        again = self.claim("admin")
        self.assertEqual(again["id"], job["id"])
        self.assertEqual(again["attempts"], 2)
        self.as_("admin").post(f"/api/ai/jobs/{job['id']}/fail", json={"error": "codex 退出码 1"})
        t.join(10)
        self.assertIsInstance(box.get("error"), registry.ModelUnavailable)
        self.assertIn("codex 退出码 1", str(box["error"]))

    def test_ai_worker_token_is_narrow(self):
        self.assertTrue(api_tokens.allows(frozenset({"ai_worker"}), "GET", "/api/ai/jobs/next"))
        self.assertTrue(api_tokens.allows(frozenset({"ai_worker"}), "POST", "/api/ai/jobs/{job_id}/result"))
        self.assertFalse(api_tokens.allows(frozenset({"ai_worker"}), "GET", "/api/feeds"))
        self.assertFalse(api_tokens.allows(frozenset({"ai_worker"}), "GET", "/api/ai/providers"))
        made = self.as_("alice").post("/api/integrations/api/tokens", json={"name": "my pc", "scopes": ["ai_worker"]})
        self.assertEqual(made.status_code, 201)
        bearer = TestClient(self.app, headers={"Authorization": f"Bearer {made.json()['token']}"})
        self.assertEqual(bearer.get("/api/ai/jobs/next", params={"wait": 0}).status_code, 204)
        self.assertEqual(bearer.get("/api/feeds").status_code, 403)

    def test_preference_validation(self):
        with self.scope() as db:
            with self.assertRaises(ValueError):
                user_preferences.save(db, self.ids["alice"], {"ai_backend": "cloud"})
            with self.assertRaises(ValueError):
                user_preferences.save(db, self.ids["alice"], {"ai_agent_kind": "gpt"})
            self.assertIsNone(ai_jobs.own_agent_kind(db, self.ids["alice"]))
            user_preferences.save(db, self.ids["alice"], {"ai_backend": "my_agent"})
            self.assertEqual(ai_jobs.own_agent_kind(db, self.ids["alice"]), "any")


if __name__ == "__main__":
    unittest.main()
