"""AI page source integrity, queue leases, API and purpose-specific model routing."""
import json
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

try:
    from owner import own_all
except ImportError:
    from tests.owner import own_all
from app.api.routes import router
from app.db import get_db
from app.models import Entry, Feed, FeedKind
from app.services import ai_pages as pages, llm


PAGE = {"title": "测试项目阅读页", "lead": "这是解决某一问题的开源项目。", "facts": [{"label": "星标", "value": "1234"}],
        "sections": [{"heading": "用途", "paragraphs": ["来源中的完整说明。"], "bullets": ["保留事实"]}],
        "links": [], "limitations": []}


class AIPageTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Feed.__table__.create(self.engine)
        Entry.__table__.create(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.feed = Feed(kind=FeedKind.github_trending, external_id='daily', title='GitHub Trending', ai_page_enabled=True)
        self.db.add(self.feed); self.db.flush()
        self.entry = Entry(feed_id=self.feed.id, external_id='one', title='#1 owner/repo',
                           url='https://github.com/owner/repo', content_text='Rank 1. Stars 1234. Today +98. Python.',
                           page_content_text='Full README: capabilities, setup and limitations.',
                           page_content_html='<a href="/owner/repo/docs">Docs</a>', page_status='ready',
                           published_at=datetime.now(timezone.utc))
        self.db.add(self.entry); own_all(self.engine, self.db); self.db.commit()
        self.conf = {'ai_page_enabled': True, 'ai_page_model': 'workbuddy/deepseek-v4.1-flash', 'ai_page_prompt': '用途优先'}
        self.settings = patch('app.services.ai_pages.runtime_settings.load', return_value=self.conf)
        self.settings.start()

    def tearDown(self):
        self.settings.stop(); self.db.close(); self.engine.dispose()

    def queue(self, **kwargs):
        result = pages.enqueue(self.db, self.entry, self.feed, self.conf, **kwargs)
        self.db.commit()
        return result

    def claim(self):
        job = pages.claim(self.db, self.conf)
        self.db.commit()
        return job

    def test_generation_uses_full_source_and_rank_without_overwriting_original(self):
        old = (self.entry.title, self.entry.content_text, self.entry.page_content_text)
        source = pages.source_for(self.entry, self.feed, self.conf)
        response = dict(PAGE, links=[{'label': '恶意', 'url': 'javascript:alert(1)'},
                                    {'label': '编造', 'url': 'https://example.org/invented'},
                                    {'label': '文档', 'url': 'https://github.com/owner/repo/docs'}])
        with patch.object(llm, 'chat', return_value=json.dumps(response, ensure_ascii=False)) as chat:
            page = pages.generate(source, self.conf, self.entry.id)
        sent = json.loads(chat.call_args.args[0][1]['content'])
        self.assertIn('Stars 1234', sent['feed_content'])
        self.assertIn('Full README', sent['webpage_content'])
        self.assertEqual(chat.call_args.kwargs['model_key'], 'ai_page_model')
        self.assertEqual([link.url for link in page.links], [self.entry.url, 'https://github.com/owner/repo/docs'])
        self.assertEqual(old, (self.entry.title, self.entry.content_text, self.entry.page_content_text))

    def test_cache_dedupe_and_force_keep_last_success(self):
        self.assertTrue(self.queue())
        self.assertFalse(self.queue())
        job = self.claim()
        self.assertIsNotNone(job)
        self.assertIsNone(self.claim())
        self.assertFalse(self.queue(force=True))
        pages.complete(self.db, job, pages.ReadingPage.model_validate(PAGE)); self.db.commit()
        self.assertFalse(self.queue())
        self.assertTrue(self.queue(force=True))
        self.assertIsNotNone(self.entry.ai_page_json)

    def test_stale_result_cannot_replace_new_source_or_lease(self):
        self.queue(); first = self.claim()
        self.entry.page_content_text = 'Updated source.'; self.db.commit()
        pages.complete(self.db, first, pages.ReadingPage.model_validate(PAGE)); self.db.commit()
        self.assertEqual(self.entry.ai_page_status, 'pending')
        self.assertIsNone(self.entry.ai_page_json)
        second = self.claim()
        pages.complete(self.db, first, error=RuntimeError('stale'))
        self.assertEqual(self.entry.ai_page_status, 'running')
        pages.complete(self.db, second, pages.ReadingPage.model_validate(PAGE)); self.db.commit()
        self.assertEqual(self.entry.ai_page_status, 'ready')

    def test_prompt_change_invalidates_cache_and_failure_preserves_page(self):
        self.queue(); job = self.claim()
        pages.complete(self.db, job, pages.ReadingPage.model_validate(PAGE)); self.db.commit()
        cached = self.entry.ai_page_json
        self.feed.ai_page_prompt = '先写使用场景'; self.db.commit()
        self.assertTrue(self.queue())
        job = self.claim()
        pages.complete(self.db, job, error=RuntimeError('https://secret.example/key=PRIVATE'))
        self.db.commit()
        self.assertEqual(self.entry.ai_page_json, cached)
        self.assertNotIn('PRIVATE', self.entry.ai_page_error)
        self.assertIsNotNone(self.entry.ai_page_retry_at)
        self.assertFalse(self.queue())
        self.assertIsNone(self.claim())
        self.entry.ai_page_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.entry.ai_page_attempts = 3; self.db.commit()
        self.assertIsNone(self.claim())

    def test_model_change_requeues_failed_page(self):
        self.queue(); job = self.claim()
        pages.complete(self.db, job, error=pages.AIPageError('额度不足')); self.db.commit()
        self.assertFalse(self.queue())
        self.conf['ai_page_model'] = 'another/model'
        self.assertTrue(self.queue())

    def test_prefetch_only_enabled_active_feeds_latest_two_and_waits_for_webpage(self):
        self.feed.ai_page_enabled = False
        self.assertEqual(pages.prefetch(self.db, self.conf), 0)
        self.feed.ai_page_enabled = True
        self.entry.page_status = 'running'
        self.assertEqual(pages.prefetch(self.db, self.conf), 0)
        self.entry.page_status = 'ready'; self.db.commit()
        self.assertEqual(pages.prefetch(self.db, self.conf), 1)
        self.assertEqual(pages.prefetch(self.db, self.conf), 0)
        self.feed.is_active = False; self.db.commit()
        self.assertIsNone(self.claim())

    def test_invalid_or_oversized_output_rejected(self):
        with patch.object(llm, 'chat', return_value='{"title":"x","lead":"y","sections":[]}'):
            with self.assertRaises(pages.AIPageError):
                pages.generate(pages.source_for(self.entry, self.feed, self.conf), self.conf, 1)
        source = pages.source_for(self.entry, self.feed, self.conf)
        source['webpage_content'] = 'a' * 150000
        with patch.object(llm, 'chat') as call:
            with self.assertRaises(pages.AIPageError): pages.generate(source, self.conf, 1)
            call.assert_not_called()

    def test_provider_quota_message_is_actionable_and_not_retried(self):
        source = pages.source_for(self.entry, self.feed, self.conf)
        with patch.object(llm, 'chat', return_value='当前积分余额不足，请充值。'):
            with self.assertRaisesRegex(pages.AIPageError, '余额或额度不足'):
                pages.generate(source, self.conf, 1)
        self.queue(); job = self.claim()
        pages.complete(self.db, job, error=pages.AIPageError('余额或额度不足'))
        self.assertIsNone(self.entry.ai_page_retry_at)
        with patch.object(llm, 'chat', return_value=json.dumps(dict(PAGE, lead='如何处理积分余额不足的问题'))):
            self.assertIn('余额不足', pages.generate(source, self.conf, 1).lead)

    def test_api_feed_controls_queue_and_cached_page(self):
        app = FastAPI(); app.include_router(router, prefix='/api')
        app.dependency_overrides[get_db] = lambda: self.db
        with TestClient(app) as client, patch.object(llm, 'available', return_value=True), patch.object(pages, 'process_one'):
            response = client.patch(f'/api/feeds/{self.feed.id}', json={'ai_page_enabled': False, 'ai_page_prompt': '场景优先'})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertFalse(response.json()['ai_page_enabled'])
            self.assertEqual(response.json()['ai_page_prompt'], '场景优先')
            response = client.post(f'/api/entries/{self.entry.id}/ai-page')
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()['ai_page_status'], 'pending')
            self.assertEqual(response.json()['content_text'], self.entry.page_content_text)
            with patch.object(llm, 'available', return_value=False):
                self.assertEqual(client.post(f'/api/entries/{self.entry.id}/ai-page').status_code, 503)

    def test_github_classification(self):
        self.assertTrue(pages.github_source(self.feed))
        self.assertTrue(pages.github_source(Feed(kind=FeedKind.rss, title='GitHub更新', external_id='rss')))
        self.assertFalse(pages.github_source(Feed(kind=FeedKind.rss, title='其他', external_id='https://example.org')))

    def test_source_images_and_per_article_prompt_reach_html_generation(self):
        self.entry.ai_page_prompt = '写成图文教程，保留步骤和代码'
        self.entry.page_content_html = '<p>README</p><img src="https://images.example/diagram.png" alt="架构图"><img src="https://img.shields.io/badge/test" alt="badge">'
        source = pages.source_for(self.entry, self.feed, self.conf)
        self.assertEqual(source['entry_requirements'], self.entry.ai_page_prompt)
        self.assertEqual(source['source_images'], [{'url': 'https://images.example/diagram.png', 'alt': '架构图'}])
        response = dict(PAGE, html='<section><h2>架构说明</h2><img src="https://images.example/diagram.png" alt="架构图"><p>'+'来源正文与步骤。'*30+'</p></section>')
        with patch.object(llm, 'chat', return_value=json.dumps(response)) as call:
            page = pages.generate(source, self.conf, self.entry.id)
        self.assertIn('diagram.png', page.html)
        self.assertIn('source_images', call.call_args.args[0][1]['content'])

    def test_html_sanitization_keeps_layout_and_sources_but_removes_execution(self):
        from app.services.ai_page_html import sanitize
        source={'url':self.entry.url,'source_links':[self.entry.url],'source_images':[{'url':'https://images.example/a.png','alt':'图'}]}
        raw='<style>.grid{display:grid;grid-template-columns:1fr 1fr;background:url(https://evil.test/a)} @import "https://evil.test/a.css";</style><script>alert(1)</script><iframe src="https://evil.test"></iframe><div class="grid" onclick="alert(2)"><img src="https://evil.test/a.png"><img src="https://images.example/a.png" onerror="alert(3)"><table><tr><td>保留表格</td></tr></table><a href="javascript:alert(4)">坏链接</a><a href="'+self.entry.url+'">来源</a></div>'
        clean=sanitize(raw,source)
        self.assertNotIn('<script',clean);self.assertNotIn('<iframe',clean)
        self.assertNotIn('onclick',clean);self.assertNotIn('onerror',clean)
        self.assertNotIn('evil.test',clean);self.assertNotIn('javascript:',clean)
        self.assertIn('display:grid',clean);self.assertIn('<table>',clean)
        self.assertIn('https://images.example/a.png',clean);self.assertIn('noopener',clean)

    def test_previously_cached_relative_image_can_be_repaired_without_model_call(self):
        from app.services.ai_page_html import sanitize
        source={'url':'https://github.com/a/b','source_links':[],'source_images':[{'url':'https://raw.githubusercontent.com/a/b/main/docs/logo.png','alt':'Logo'}]}
        fixed=sanitize('<img src="https://github.com/a/b/docs/logo.png">',source)
        self.assertIn('https://raw.githubusercontent.com/a/b/main/docs/logo.png',fixed)

    def test_legacy_page_and_missing_html_have_a_complete_text_fallback(self):
        legacy=pages.ReadingPage.model_validate(PAGE)
        self.assertIsNone(legacy.html)
        source=pages.source_for(self.entry,self.feed,self.conf)
        with patch.object(llm,'chat',return_value=json.dumps(PAGE)):
            generated=pages.generate(source,self.conf,self.entry.id)
        self.assertIn('来源中的完整说明',generated.html)

    def test_html_only_response_derives_complete_text_with_code_and_tables(self):
        source=pages.source_for(self.entry,self.feed,self.conf)
        body='<h2>完整功能</h2><p>功能一与功能二的详细描述。</p><h2>安装与示例</h2><pre>install tool\ntool run --all</pre><table><tr><th>参数</th><th>用途</th></tr><tr><td>--all</td><td>全部任务</td></tr></table><p>末尾的限制说明不能丢失。</p>'
        response={key:value for key,value in PAGE.items() if key!='sections'}
        response['html']=body
        with patch.object(llm,'chat',return_value=json.dumps(response)):
            page=pages.generate(source,self.conf,1)
        text='\n'.join(p for section in page.sections for p in section.paragraphs)
        self.assertIn('install tool\ntool run --all',text)
        self.assertIn('--all | 全部任务',text)
        self.assertIn('末尾的限制说明不能丢失',text)

    def test_article_prompt_api_is_persisted_and_does_not_destroy_old_page(self):
        self.entry.ai_page_json=json.dumps(PAGE);self.db.commit()
        original=self.entry.content_text
        app=FastAPI();app.include_router(router,prefix='/api')
        app.dependency_overrides[get_db]=lambda:self.db
        with TestClient(app) as client,patch.object(llm,'available',return_value=True),patch.object(pages,'process_one'):
            response=client.post(f'/api/entries/{self.entry.id}/ai-page?force=true',json={'prompt':'保留所有使用步骤，图文并茂'})
            self.assertEqual(response.status_code,202,response.text)
            self.assertEqual(response.json()['ai_page_prompt'],'保留所有使用步骤，图文并茂')
            self.assertEqual(response.json()['ai_page']['title'],PAGE['title'])
            self.assertEqual(self.entry.content_text,original)
            self.assertEqual(client.post(f'/api/entries/{self.entry.id}/ai-page',json={'prompt':'a'*6001}).status_code,422)

    def test_purpose_specific_model_and_effort_reach_registry(self):
        conf = {'ai_model': 'old/model', 'ai_reasoning_effort': 'max',
                'ai_page_model': 'new/provider/model', 'ai_page_reasoning_effort': 'high',
                'translate_model': 'trans/model', 'translate_reasoning_effort': 'low'}
        with patch.object(llm, 'session_scope', return_value=nullcontext(self.db)), patch.object(llm.registry, 'run_agent', return_value=SimpleNamespace(output='ok')) as call:
            llm.chat([{'role': 'user', 'content': 'x'}], conf, model_key='ai_page_model')
            self.assertEqual(call.call_args.kwargs['spec'], 'new/provider/model')
            self.assertEqual(call.call_args.kwargs['model_settings']['openai_reasoning_effort'], 'high')
        with patch.object(llm, 'session_scope', return_value=nullcontext(self.db)), patch.object(llm.registry, 'run_agent', return_value=SimpleNamespace(output='ok')) as call:
            llm.chat([{'role': 'user', 'content': 'x'}], conf, model_key='translate_model')
            self.assertEqual(call.call_args.kwargs['spec'], 'trans/model')
            self.assertEqual(call.call_args.kwargs['model_settings']['openai_reasoning_effort'], 'low')


if __name__ == '__main__':
    unittest.main()
