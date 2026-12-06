import unittest
from datetime import date
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from app.models import Base, Entry, Feed, FeedKind, ToolTopic
from app.services import tool_topics as tt

def topic(slug, title='拼豆工作室', **kw):
    return {'slug': slug, 'title': title, 'pitch': '一句话', 'hot': {'source': 'xhs', 'title': '拼豆'}, **kw}

class ToolTopicTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://'); Base.metadata.create_all(self.engine); self.db = Session(self.engine)
    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def test_ingest_creates_topics_and_one_report_entry_in_the_ops_folder(self):
        out = tt.ingest(self.db, {'day': '2026-11-25', 'topics': [topic('bead-studio'), topic('bad slug'), topic('trip-planner', '旅行')]})
        self.db.commit()
        self.assertEqual(out['created'], 2)
        entry = self.db.get(Entry, out['entry_id'])
        feed = self.db.get(Feed, entry.feed_id)
        self.assertEqual((feed.kind, feed.folder, entry.author), (FeedKind.push, '运营日报', 'ToolScout'))
        self.assertEqual(tt.day_of_entry(entry), date(2026, 11, 25))
        again = tt.ingest(self.db, {'day': '2026-11-25', 'topics': [topic('bead-studio', '新标题')]})
        self.assertEqual((again['created'], again['kept'], again['entry_id']), (0, 1, entry.id))
        self.assertEqual(self.db.scalar(select(func.count(Entry.id))), 1)

    def test_reingest_does_not_overwrite_a_selected_plan(self):
        tt.ingest(self.db, {'day': '2026-11-25', 'topics': [topic('bead-studio')]})
        row = self.db.scalar(select(ToolTopic))
        tt.act(self.db, row.id, 'select', '做成工作室管理')
        tt.ingest(self.db, {'day': '2026-11-25', 'topics': [topic('bead-studio', '被改掉的标题')]})
        self.assertEqual(row.title, '拼豆工作室')
        self.assertEqual(row.note, '做成工作室管理')

    def test_transitions_and_build_queue(self):
        tt.ingest(self.db, {'day': '2026-11-25', 'topics': [topic('bead-studio'), topic('trip-planner')]})
        a, b = self.db.scalars(select(ToolTopic).order_by(ToolTopic.rank)).all()
        with self.assertRaises(ValueError):
            tt.act(self.db, a.id, 'unselect')
        tt.act(self.db, a.id, 'select'); tt.act(self.db, b.id, 'skip')
        self.assertEqual([p['slug'] for p in tt.pending(self.db)], ['bead-studio'])
        tt.mark(self.db, a.id, 'building', {})
        self.assertEqual(tt.pending(self.db), [])
        with self.assertRaises(ValueError):
            tt.act(self.db, a.id, 'unselect')
        tt.mark(self.db, a.id, 'failed', {'error': '冒烟测试不过'})
        tt.act(self.db, a.id, 'retry')
        tt.mark(self.db, a.id, 'published', {'result': {'url': 'https://tools.example.com/t/bead-studio'}})
        view = tt.board(self.db, date(2026, 11, 25))
        self.assertEqual(view['counts']['published'], 1)
        self.assertEqual(view['topics'][0]['result']['url'], 'https://tools.example.com/t/bead-studio')
        self.assertEqual(view['counts']['skipped'], 1)

    def test_fallback_html_escapes_model_text(self):
        out = tt.ingest(self.db, {'day': '2026-11-25', 'topics': [topic('bead-studio', '<img src=x onerror=1>')]})
        entry = self.db.get(Entry, out['entry_id'])
        self.assertNotIn('<img', entry.content_html)

if __name__ == '__main__':
    unittest.main()
