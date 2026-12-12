import unittest

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.models import Base, ChangeReview, Entry, Feed, FeedKind
from app.services import change_reports as cr


def item(issue, title='侧栏提示', **kw):
    return {'issue': issue, 'title': title, 'summary': '选中项更醒目', 'verify': '左侧分组栏', **kw}


class ChangeReportTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://'); Base.metadata.create_all(self.engine); self.db = Session(self.engine)

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def test_ingest_makes_one_report_entry_in_the_ops_folder(self):
        out = cr.ingest(self.db, {'release': 'v1.0.2', 'items': [item(3), item(4, '滚动标已读'), {'issue': 'x'}]})
        self.db.commit()
        self.assertEqual((out['created'], out['items']), (2, 2))
        entry = self.db.get(Entry, out['entry_id'])
        feed = self.db.get(Feed, entry.feed_id)
        self.assertEqual((feed.kind, feed.folder, entry.author, entry.title), (FeedKind.push, '运营日报', 'AutoFix', '修改报告 · v1.0.2'))
        self.assertEqual(cr.release_of_entry(entry), 'v1.0.2')
        again = cr.ingest(self.db, {'release': 'v1.0.2', 'items': [item(3, '新标题')]})
        self.assertEqual((again['created'], again['entry_id']), (0, entry.id))
        self.assertEqual(self.db.scalar(select(func.count(Entry.id))), 1)

    def test_bad_release_or_items_are_rejected(self):
        with self.assertRaises(ValueError):
            cr.ingest(self.db, {'release': '1.0', 'items': [item(1)]})
        with self.assertRaises(ValueError):
            cr.ingest(self.db, {'release': 'v1.0.0', 'items': [{'issue': 0, 'title': 'x'}]})

    def test_accept_reject_and_sync(self):
        cr.ingest(self.db, {'release': 'v1.0.2', 'items': [item(3), item(4)]})
        a, b = self.db.scalars(select(ChangeReview).order_by(ChangeReview.issue)).all()
        with self.assertRaises(ValueError):
            cr.act(self.db, b.id, 'reject', '  ')          # 打回必须写意见
        cr.act(self.db, a.id, 'accept')
        cr.act(self.db, b.id, 'reject', '默认应该打开')
        self.assertEqual([d['issue'] for d in cr.decisions(self.db)], [3, 4])
        self.assertEqual(cr.decisions(self.db)[1]['note'], '默认应该打开')
        cr.mark_synced(self.db, a.id)
        self.assertEqual([d['issue'] for d in cr.decisions(self.db)], [4])
        with self.assertRaises(ValueError):
            cr.act(self.db, a.id, 'undo')                  # 已同步的不能再改

    def test_new_release_supersedes_unreviewed_older_one(self):
        cr.ingest(self.db, {'release': 'v1.0.1', 'items': [item(3)]})
        cr.ingest(self.db, {'release': 'v1.0.3', 'items': [item(3)]})
        old, new = self.db.scalars(select(ChangeReview).order_by(ChangeReview.id)).all()
        self.assertEqual((old.status, new.status), ('superseded', 'pending'))
        board = cr.board(self.db)
        self.assertEqual(board['release'], 'v1.0.3')
        self.assertEqual(board['releases'], ['v1.0.3', 'v1.0.1'])


if __name__ == '__main__':
    unittest.main()
