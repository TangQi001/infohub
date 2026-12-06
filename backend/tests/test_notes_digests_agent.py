"""Tests for inline entry notes, folder daily digests, and context-aware AI agent.

Run: python -m unittest discover -s tests -p test_notes_digests_agent.py -v
"""
from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.agent import AgentContext, _build_context_block
from app.api.folder_digests import router as folder_digests_router
from app.api.notes import router as notes_router
from app.api.routes import router as main_router
from app.db import get_db
from app.models import Base, Entry, EntryNote, Feed, FeedKind, Folder, FolderDigest
from app.services import folder_digests as digest_svc
from app.services import hub_tools
try:
    from owner import own_all
except ImportError:
    from tests.owner import own_all


class NotesDigestsAgentTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.app = FastAPI()
        for r in (main_router, notes_router, folder_digests_router):
            self.app.include_router(r, prefix="/api")
        self.app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(self.app)

        self.now = datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)
        self.feed = Feed(
            title="Infisical Blog",
            kind=FeedKind.rss,
            external_id="https://infisical.com/rss.xml",
            folder="运营日报",
        )
        self.db.add(self.feed)
        self.db.flush()
        self.entry = Entry(
            feed_id=self.feed.id,
            external_id="infisical-1",
            title="Infisical Secrets Platform",
            title_translated="Infisical 开源密钥平台",
            url="https://infisical.com/blog/1",
            content_text="Infisical is an open source platform for managing secrets.",
            translation="Infisical 是一个用于保护秘密、证书、访问和人工智能代理的开源平台。",
            published_at=self.now,
        )
        self.db.add(self.entry)
        self.db.flush()
        self.uid = own_all(self.engine, self.db)
        self.folder = Folder(owner_id=self.uid, name="运营日报", icon="📰", sort_order=0)
        self.db.add(self.folder)
        self.db.commit()

    def tearDown(self):
        self.client.close()
        self.db.close()

    def test_notes_crud_and_search(self):
        r = self.client.post(
            f"/api/entries/{self.entry.id}/notes",
            json={
                "quote": "Infisical 是一个用于保护秘密、证书、访问和人工智能代理的开源平台。",
                "note": "可以用来统一管理团队的 API 密钥和 Agent 凭据",
                "color": "green",
                "reading_mode": "translation",
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        created = r.json()
        self.assertEqual(created["color"], "green")
        self.assertEqual(created["entry_id"], self.entry.id)
        self.assertEqual(created["folder"], "运营日报")

        # List by entry
        r_entry = self.client.get(f"/api/entries/{self.entry.id}/notes")
        self.assertEqual(r_entry.status_code, 200)
        self.assertEqual(len(r_entry.json()), 1)

        # List all + search + color filter
        r_all = self.client.get("/api/notes", params={"color": "green", "search": "API 密钥"})
        self.assertEqual(r_all.status_code, 200)
        self.assertEqual(len(r_all.json()), 1)

        # Update color & note
        r_patch = self.client.patch(f"/api/notes/{created['id']}", json={"color": "blue", "note": "更新后的想法"})
        self.assertEqual(r_patch.status_code, 200)
        self.assertEqual(r_patch.json()["color"], "blue")
        self.assertEqual(r_patch.json()["note"], "更新后的想法")

        # Delete
        r_del = self.client.delete(f"/api/notes/{created['id']}")
        self.assertEqual(r_del.status_code, 204)
        self.assertEqual(self.client.get("/api/notes").json(), [])

    def test_folder_digest_config_and_generation(self):
        # Toggle daily_digest_enabled via PATCH /api/folders/{id}
        r = self.client.patch(
            f"/api/folders/{self.folder.id}",
            json={"daily_digest_enabled": True, "daily_digest_hour": 9},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["daily_digest_enabled"])
        self.assertEqual(r.json()["daily_digest_hour"], 9)

        # Generate digest synchronously using mocked llm.chat and session_scope
        fake_llm_reply = json.dumps({
            "headline": "开源密钥管理与 AI 代理安全升温",
            "overview": "今天运营日报分组聚焦开源基础设施安全，Infisical 面向 AI 代理的凭据治理值得关注。",
            "highlights": [
                {
                    "entry_id": self.entry.id,
                    "title": "Infisical 开源密钥与 AI 代理安全平台",
                    "source": "Infisical Blog",
                    "url": self.entry.url,
                    "summary": "提供统一的秘密、证书和 AI 代理访问治理能力。",
                }
            ],
            "trends": ["AI Agent 凭据安全成为新焦点"],
            "takeaways": ["可调研 Infisical 接入内部服务"],
        }, ensure_ascii=False)

        from contextlib import contextmanager

        @contextmanager
        def fake_scope():
            yield self.db
            self.db.commit()

        with patch("app.api.folder_digests.llm.available", return_value=True), \
             patch("app.api.folder_digests.runtime_settings.load", return_value={"ai_model": "mock/test"}), \
             patch("app.services.folder_digests.session_scope", fake_scope), \
             patch("app.services.folder_digests.runtime_settings.load", return_value={"ai_model": "mock/test"}), \
             patch("app.services.folder_digests.llm.chat", return_value=fake_llm_reply):
            r_gen = self.client.post(
                f"/api/folders/{self.folder.id}/digests/generate",
                json={"digest_date": "2026-12-06"},
            )
            self.assertEqual(r_gen.status_code, 202, r_gen.text)

        r_list = self.client.get(f"/api/folders/{self.folder.id}/digests")
        self.assertEqual(r_list.status_code, 200)
        digests = r_list.json()
        self.assertEqual(len(digests), 1)
        self.assertEqual(digests[0]["status"], "ready")
        self.assertEqual(digests[0]["headline"], "开源密钥管理与 AI 代理安全升温")
        self.assertEqual(len(digests[0]["payload"]["highlights"]), 1)
        self.assertEqual(digests[0]["payload"]["highlights"][0]["entry_id"], self.entry.id)

    def test_agent_context_and_tools(self):
        note = EntryNote(
            user_id=self.uid,
            entry_id=self.entry.id,
            quote="保护秘密、证书",
            note="核心亮点",
            color="yellow",
        )
        self.db.add(note)
        self.db.commit()

        ctx = AgentContext(
            workspace="infohub",
            view="folder",
            folder_id=self.folder.id,
            folder_name=self.folder.name,
            entry_id=self.entry.id,
            selected_quote="人工智能代理",
        )
        block = _build_context_block(self.db, self.uid, ctx, "reader")
        self.assertIn("运营日报", block)
        self.assertIn("Infisical 开源密钥平台", block)
        self.assertIn("核心亮点", block)
        self.assertIn("人工智能代理", block)

        # Ensure new tools are registered in hub_tools
        for name in (
            "list_notes",
            "create_note",
            "update_note",
            "delete_note",
            "configure_folder_digest",
            "list_folder_digests",
            "generate_folder_digest",
            "create_video_from_entry",
            "publish_article",
        ):
            self.assertIn(name, hub_tools.BY_NAME)


if __name__ == "__main__":
    unittest.main()
