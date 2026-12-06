import unittest
from datetime import date,datetime,timezone
from unittest.mock import patch
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from app.models import Base,Feed,Entry,Folder,FeedKind
from app.services import publishhub_reports as reports

PAYLOAD={'day':'2026-10-31','summary':{'new_jobs':2,'new_targets':3,'submitted':1,'published':1,'failed':0,'needs_review':1},'platforms':[],'accounts':[], 'work_metrics':{'sampled_works':0},'notes':['No fake data.']}
class ReportTests(unittest.TestCase):
 def setUp(self):
  self.engine=create_engine('sqlite://');Base.metadata.create_all(self.engine);self.db=Session(self.engine)
 def tearDown(self):self.db.close();self.engine.dispose()
 def test_report_is_a_readable_idempotent_push_entry_in_a_real_folder(self):
  with patch.object(reports.publishhub_client,'daily_facts',return_value=PAYLOAD) as fetch:
   entry,created=reports.generate(self.db,date(2026,10,31));self.db.commit()
   again,created_again=reports.generate(self.db,date(2026,10,31))
   self.assertTrue(created);self.assertFalse(created_again);self.assertEqual(entry.id,again.id);self.assertEqual(fetch.call_count,1)
   feed=self.db.get(Feed,entry.feed_id);self.assertEqual(feed.kind,FeedKind.push);self.assertEqual(feed.folder,'运营日报')
   self.assertIn('暂缺',entry.content_html);self.assertFalse(entry.is_read);self.assertEqual(self.db.scalar(select(func.count(Entry.id))),1)
 def test_escape_external_account_names_and_keep_unknown_changes(self):
  payload={**PAYLOAD,'accounts':[{'label':'<script>alert(1)</script>','platform':'xhs','followers':12,'works_count':3,'fans_delta':None}], 'work_metrics':{'sampled_works':1,'comparable_works':0,'totals':{'views':10},'changes':{'views':None}}}
  html,text=reports.render_report(payload)
  self.assertNotIn('<script>',html);self.assertIn('&lt;script&gt;',html);self.assertIn('缺少基线',html)
 def test_scheduler_uses_beijing_08_and_does_not_run_early(self):
  with patch.object(reports,'generate') as generate:
   reports.run_due(self.db,datetime(2026,11,2,0,0,tzinfo=timezone.utc));generate.assert_called_once_with(self.db,date(2026,11,1))
   generate.reset_mock();reports.run_due(self.db,datetime(2026,11,1,0,0,tzinfo=timezone.utc));generate.assert_called_once_with(self.db,date(2026,10,31))
   generate.reset_mock();reports.run_due(self.db,datetime(2026,10,31,23,59,tzinfo=timezone.utc));generate.assert_not_called()
 def test_delta_rendering(self):
  payload={**PAYLOAD,'work_metrics':{'sampled_works':1,'totals':{'views':20},'changes':{'views':-2}}}
  html,_=reports.render_report(payload);self.assertIn('-2',html)

if __name__=='__main__':unittest.main()

