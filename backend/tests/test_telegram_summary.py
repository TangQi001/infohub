import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.models import Base, Entry, Feed, FeedKind, Folder, PluginItem, PluginState
from app.services import telegram_summary as ts

DATA = {
    "start": "2026-12-07T08:10:00+00:00", "end": "2026-12-07T14:10:00+00:00", "configured": 100, "active": 41,
    "received": 12923, "sampled": 180, "reviewed": 41, "batches": 6, "completed": 5, "model": "m/x",
    "sections": {
        "relays": [
            {"station": "B站", "model": "GPT", "multiplier": "0.15x", "note": "不降智", "order": {"group": "GPT / OpenAI", "amount": "0.15"},
             "evidence": [{"url": "https://t.me/aa8api/8112", "source": "aa8 API"}, {"url": "javascript:alert(1)", "source": "bad"}]},
            {"station": "A站", "model": "GPT", "multiplier": "0.06x", "order": {"group": "GPT / OpenAI", "amount": "0.06"}},
        ],
        "deals": [{"shop": "牟利ai", "item": "老号", "price": "¥5.5 起", "order": {"group": "CNY", "amount": "5.5"}}],
        "news": [{"title": "<b>标题</b>", "summary": "摘要", "evidence": []}],
    },
}


class TelegramSummaryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_render_groups_sorts_and_escapes(self):
        html, text = ts.render(DATA)
        self.assertLess(html.index("A站"), html.index("B站"))            # 组内倍率从低到高
        self.assertIn('href="https://t.me/aa8api/8112"', html)
        self.assertNotIn("javascript:", html)                            # 只放 t.me 的原帖链接
        self.assertIn("&lt;b&gt;标题&lt;/b&gt;", html)                    # 内容一律转义
        self.assertIn("1 批未完成", html)
        self.assertNotIn("<", text)

    def test_ingest_makes_a_subscription_entry_in_the_telegram_folder(self):
        out = ts.ingest(self.db, DATA)
        feed = self.db.get(Feed, out["feed_id"])
        entry = self.db.get(Entry, out["entry_id"])
        self.assertEqual((feed.kind, feed.external_id, feed.folder, feed.title), (FeedKind.push, "telegram:summary", "Telegram", "Telegram · AI 汇总"))
        self.assertEqual(entry.title, "Telegram · AI 汇总 · 12-07 22:10")  # 北京时间
        self.assertTrue(self.db.scalar(select(Folder).where(Folder.name == "Telegram")))
        again = ts.ingest(self.db, {**DATA, "model": "m/y"})                # 同一窗口：更新同一篇
        self.assertEqual((again["created"], again["entry_id"]), (False, entry.id))
        later = ts.ingest(self.db, {**DATA, "end": "2026-12-07T20:10:00+00:00"})
        self.assertNotEqual(later["entry_id"], entry.id)
        self.assertEqual(self.db.scalar(select(func.count(Entry.id))), 2)
        self.assertEqual(self.db.scalar(select(func.count(Feed.id))), 1)

    def test_bad_data_is_rejected(self):
        for bad in ({}, {"end": "垃圾"}, []):
            with self.assertRaises(ValueError):
                ts.ingest(self.db, bad)

    def test_hook_mirrors_latest_and_hides_the_sidebar_entry(self):
        self.db.add(PluginState(id=ts.DATA_PLUGIN, enabled=True, exposed=False, custom=True, name="Telegram · AI 汇总", level="admin", config="{}"))
        self.db.flush()
        item = SimpleNamespace(key="latest", data=DATA)
        with patch("app.plugins.enabled", return_value=True):
            self.assertIsNone(ts.on_plugin_items(self.db, "someone-else", [item]))
            self.assertIsNone(ts.on_plugin_items(self.db, ts.DATA_PLUGIN, [SimpleNamespace(key="other", data=DATA)]))
            out = ts.on_plugin_items(self.db, ts.DATA_PLUGIN, [item])
        self.assertTrue(out["created"])
        self.assertEqual(json.loads(self.db.get(PluginState, ts.DATA_PLUGIN).config), {"sidebar": False})

    def test_hook_does_nothing_when_the_module_is_off(self):
        with patch("app.plugins.enabled", return_value=False):
            self.assertIsNone(ts.on_plugin_items(self.db, ts.DATA_PLUGIN, [SimpleNamespace(key="latest", data=DATA)]))
        self.assertEqual(self.db.scalar(select(func.count(Feed.id))), 0)

    def test_sync_backfills_from_the_data_plugin(self):
        with self.assertRaises(LookupError):
            ts.sync(self.db)
        self.db.add(PluginItem(plugin_id=ts.DATA_PLUGIN, key="latest", title="x", data=json.dumps(DATA)))
        self.db.flush()
        self.assertTrue(ts.sync(self.db)["created"])


if __name__ == "__main__":
    unittest.main()
