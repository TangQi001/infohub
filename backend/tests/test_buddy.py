"""Buddy integration regression tests: isolated DB, no upstream platform writes."""
import hashlib
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from app.main import app
from app.db import engine, init_db, session_scope
from app.models import Base, User, SocialAccount, BuddyReceipt, ArticlePost, OpsRequest, CreateTask, CreateTaskKind, CreateTaskStatus
from app.services import auth, runtime_settings, assets

class BuddyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if 'infohub-refactor-db' not in str(engine.url):
            raise unittest.SkipTest('Requires dedicated disposable PostgreSQL (infohub-refactor-db)')
        init_db()
    def setUp(self):
        with engine.begin() as c:
            c.execute(text('TRUNCATE '+','.join('"'+n+'"' for n in Base.metadata.tables)+' RESTART IDENTITY CASCADE'))
        runtime_settings._cache=None;runtime_settings._cache_at=0
        with session_scope() as db:
            admin=User(username='buddy-admin',role='admin',password_hash=auth.hash_password('test-only'))
            member=User(username='buddy-member',role='member',password_hash=auth.hash_password('test-only'))
            db.add_all([admin,member]);db.flush();self.admin=admin.id;self.member=member.id
            self.cookies=[auth.create_session(db,u) for u in (admin,member)]
            for p in ('csdn','zhihu','douyin','xiaohongshu'):
                db.add(SocialAccount(platform=p,key='main',name='Test',owner_id=admin.id,logged_in=True,session_enc='test-session-only'))
            db.add(SocialAccount(platform='csdn',key='member',name='Private',owner_id=member.id,logged_in=True,session_enc='test-session-only'))
        self.client=TestClient(app);self.client.cookies.set(auth.COOKIE,self.cookies[0])
    def article(self,key='a'):
        return {'request_key':'buddy-'+hashlib.sha256(key.encode()).hexdigest(),'workflow':'wb-wf-tr-gemini','title':'已核实评测','markdown':'# 真实结果','targets':[{'platform':'csdn','account':'main'}],'mode':'draft'}
    def test_admin_auth_and_catalog_scope(self):
        self.client.cookies.clear();self.assertEqual(self.client.get('/api/integrations/buddy/catalog').status_code,401)
        self.client.cookies.set(auth.COOKIE,self.cookies[1]);self.assertEqual(self.client.get('/api/integrations/buddy/catalog').status_code,403)
        self.client.cookies.set(auth.COOKIE,self.cookies[0]);r=self.client.get('/api/integrations/buddy/catalog');self.assertEqual(r.status_code,200)
        self.assertEqual(len(r.json()['accounts']),4);self.assertNotIn('test-session-only',r.text);self.assertNotIn('Private',r.text)
    def test_article_idempotency_and_payload_conflict(self):
        body=self.article();r=self.client.post('/api/integrations/buddy/articles',json=body);self.assertEqual(r.status_code,202,r.text);aid=r.json()['id']
        for _ in range(3):self.assertEqual(self.client.post('/api/integrations/buddy/articles',json=body).json()['id'],aid)
        body['markdown']='Changed';self.assertEqual(self.client.post('/api/integrations/buddy/articles',json=body).status_code,409)
        with session_scope() as db:
            self.assertEqual(len(list(db.scalars(select(ArticlePost)))),1);self.assertEqual(len(list(db.scalars(select(OpsRequest)))),1)
            a=db.get(ArticlePost,aid);self.assertEqual(a.mode,'draft');self.assertEqual(a.origin,'buddy');self.assertTrue(a.ai_generated)
    def test_concurrent_same_article_only_queues_once(self):
        body=self.article('concurrent')
        def submit(_):
            with TestClient(app) as c:
                c.cookies.set(auth.COOKIE,self.cookies[0]);r=c.post('/api/integrations/buddy/articles',json=body);return r.status_code,r.json().get('id')
        # Do not enter lifespan in multiple clients concurrently (it performs global seed migrations).
        def submit(_):
            c=TestClient(app);c.cookies.set(auth.COOKIE,self.cookies[0]);r=c.post('/api/integrations/buddy/articles',json=body);return r.status_code,r.json().get('id')
        with ThreadPoolExecutor(max_workers=5) as ex:r=list(ex.map(submit,range(5)))
        self.assertEqual({x[0] for x in r},{202});self.assertEqual(len({x[1] for x in r}),1)
        with session_scope() as db:self.assertEqual(len(list(db.scalars(select(OpsRequest)))),1)
    def test_member_account_and_logged_out_rejected(self):
        b=self.article();b['targets'][0]['account']='member';self.assertEqual(self.client.post('/api/integrations/buddy/articles',json=b).status_code,400)
        with session_scope() as db:db.scalar(select(SocialAccount).where(SocialAccount.platform=='csdn',SocialAccount.key=='main')).logged_in=False
        b=self.article();self.assertEqual(self.client.post('/api/integrations/buddy/articles',json=b).status_code,409)
        with session_scope() as db:self.assertEqual(len(list(db.scalars(select(BuddyReceipt)))),0)
    def test_video_import_duplicate_and_queue(self):
        mp4=b'\x00\x00\x00\x18ftypisom'+b'\x00'*32
        url='/api/integrations/buddy/videos/import?workflow=wb-wf-tr-gemini&title=Test'
        r=self.client.post(url,content=mp4,headers={'content-type':'video/mp4'});self.assertEqual(r.status_code,201,r.text);tid=r.json()['id']
        self.assertEqual(self.client.post(url,content=mp4,headers={'content-type':'video/mp4'}).json()['id'],tid)
        r=self.client.get('/api/integrations/buddy/videos/'+str(tid));self.assertEqual(r.status_code,200);self.assertEqual(r.content,mp4)
        b={'request_key':'buddy-'+hashlib.sha256(b'video').hexdigest(),'workflow':'wb-wf-tr-gemini','task_id':tid,'targets':{'douyin':'main'},'mode':'publish'}
        r=self.client.post('/api/integrations/buddy/videos/queue',json=b);self.assertEqual(r.status_code,202,r.text);self.assertEqual(r.json()['publish_status'],'queued')
        self.assertEqual(self.client.post('/api/integrations/buddy/videos/queue',json=b).status_code,202)
        b['request_key']='buddy-'+hashlib.sha256(b'other-key').hexdigest();self.assertEqual(self.client.post('/api/integrations/buddy/videos/queue',json=b).status_code,409)
        with session_scope() as db:
            t=db.get(CreateTask,tid);self.assertEqual(t.status,CreateTaskStatus.ready);self.assertEqual(t.origin,'buddy');self.assertEqual(t.publish_status,'queued')
    def test_invalid_video_and_size_limit(self):
        url='/api/integrations/buddy/videos/import?workflow=wb-wf-tr-gemini&title=Test'
        self.assertEqual(self.client.post(url,content=b'not a video file',headers={'content-type':'video/mp4'}).status_code,400)
        self.assertEqual(self.client.post(url,content=b'abc',headers={'content-type':'text/plain'}).status_code,415)
        with patch('app.api.buddy.MAX_VIDEO',8):
            self.assertEqual(self.client.post(url,content=b'\x00\x00\x00\x18ftypisom',headers={'content-type':'video/mp4'}).status_code,413)
        self.assertEqual(list((Path('/tmp/ih-test')/'buddy-videos').glob('.upload-*')),[])
    def test_cannot_use_member_video(self):
        with session_scope() as db:
            t=CreateTask(kind=CreateTaskKind.upload,status=CreateTaskStatus.ready,slug='member-private',owner_id=self.member,video_path='/private.mp4',review_status='review');db.add(t);db.flush();tid=t.id
        self.assertEqual(self.client.get('/api/integrations/buddy/videos/'+str(tid)).status_code,404)
        r=self.client.get('/api/integrations/buddy/catalog');self.assertEqual(r.json()['videos'],[])

if __name__=='__main__':unittest.main()
