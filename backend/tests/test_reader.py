"""Reader regressions using an isolated, in-memory database. No production writes.

Run: python -m unittest discover -s tests -p test_reader.py -v
"""
import unittest
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.routes import router
from app.db import get_db
from app.models import Entry, Feed, FeedKind
from app.services import auto_translate, tenancy
try:
    from owner import own_all
except ImportError:  # python -m unittest tests.test_reader
    from tests.owner import own_all
from app.services import translate as translation


class ReaderTests(unittest.TestCase):
    def setUp(self):
        url = os.environ.get('INFOHUB_READER_TEST_DATABASE_URL')
        if url:
            if not url.endswith('/infohub_reader_test'):
                raise RuntimeError('Only the disposable reader database is allowed')
            self.engine = create_engine(url)
            from app.models import Base
            Base.metadata.drop_all(self.engine)
        else:
            self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Feed.__table__.create(self.engine)
        Entry.__table__.create(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.app = FastAPI()
        self.app.include_router(router, prefix='/api')
        self.app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(self.app)
        self.conf = patch('app.api.routes.runtime_settings.load', return_value={
            'translate_provider': 'google', 'translate_target_lang': 'zh-CN',
        })
        self.conf.start()
        self.now = datetime(2026, 10, 26, tzinfo=timezone.utc)
        self.feeds = []
        for i, kind in enumerate([FeedKind.rss, FeedKind.hackernews, FeedKind.github_trending]):
            feed = Feed(title=f'Feed {i}', kind=kind, external_id=str(i), folder='A' if i == 0 else 'B')
            self.db.add(feed)
            self.db.flush()
            self.feeds.append(feed)
        self.uid = own_all(self.engine, self.db)

    def tearDown(self):
        self.client.close()
        self.db.close()
        self.engine.dispose()
        self.conf.stop()

    def add(self, feed=0, **kwargs):
        # 已读/收藏按人记（entry_states）：拆出来写到管理员名下。
        state = {k: kwargs.pop(k) for k in ('is_read', 'is_starred') if k in kwargs}
        entry = Entry(feed_id=self.feeds[feed].id, external_id=str(self.db.scalar(select(Entry.id).order_by(Entry.id.desc()).limit(1)) or 0),
                      title='Original headline', content_text='An English article.', published_at=self.now)
        for key, value in kwargs.items():
            setattr(entry, key, value)
        self.db.add(entry)
        self.db.flush()
        if any(state.values()):
            tenancy.upsert_states(self.db, self.uid, [entry.id], **state)
        return entry

    def is_read(self, entry_id):
        self.db.expire_all()
        state = tenancy.state_of(self.db, self.uid, entry_id)
        return bool(state and state.is_read)

    def get(self, path, **params):
        response = self.client.get('/api/' + path, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def mark(self, **body):
        response = self.client.post('/api/entries/mark-all-read', json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['updated']

    def test_bulk_reads_all_pages_and_is_idempotent(self):
        for _ in range(153): self.add()
        self.add(published_at=self.now + timedelta(days=3650))
        self.db.commit()
        self.assertEqual(len(self.get('entries')), 50)
        self.assertEqual(self.get('entries/stats'), {'total': 154, 'unread': 154})
        self.assertEqual(self.mark(), 154)
        self.assertEqual(self.mark(), 0)
        self.assertEqual(self.get('entries', unread_only=True), [])

    def test_bulk_and_counts_respect_intersecting_filters(self):
        for _ in range(60): self.add(title_translated='机器人技术', is_starred=True, pain_score=85)
        self.add(title_translated='机器人技术', is_starred=False, pain_score=85)
        self.add(title_translated='机器人技术', is_starred=True, pain_score=20)
        self.add(title_translated='另一篇文章', is_starred=True, pain_score=85)
        outside = self.add(feed=1, title_translated='机器人技术', is_starred=True, pain_score=85)
        self.db.commit()
        filters = dict(folder='A', kind='rss', starred_only=True, pain_only=True, pain_min=70, search='机器人')
        self.assertEqual(self.get('entries/stats', **filters), {'total': 60, 'unread': 60})
        self.assertEqual(self.mark(**filters), 60)
        self.assertFalse(self.is_read(outside.id))
        self.assertEqual(self.get('entries/stats')['unread'], 4)

    def test_feed_scope_and_selected_ids(self):
        first = self.add(); other = self.add(feed=1)
        self.db.commit()
        response = self.client.post('/api/entries/mark-read', json={'ids': [first.id]})
        self.assertEqual(response.json(), {'updated': 1})
        self.assertEqual(self.mark(feed_id=self.feeds[0].id), 0)
        self.assertFalse(self.is_read(other.id))

    def test_search_translated_body_and_literal_wildcards(self):
        wanted = self.add(translation='包含中文译文和100%_覆盖率')
        self.add(translation='100xx覆盖率')
        self.db.commit()
        for value in ['中文译文', '%_', '100%_']:
            self.assertEqual([e['id'] for e in self.get('entries', search=value)], [wanted.id])
        self.assertEqual(self.mark(search='%_'), 1)

    def test_timestamp_ties_do_not_drop_entries(self):
        for _ in range(127): self.add()
        self.db.commit()
        found = []
        params = {}
        while True:
            rows = self.get('entries', **params)
            found += [r['id'] for r in rows]
            if len(rows) < 50: break
            last = rows[-1]
            params = dict(before=last['published_at'], before_id=last['id'])
        self.assertEqual(len(found), 127)
        self.assertEqual(len(set(found)), 127)

    def test_radar_cursor_keeps_newer_lower_scores(self):
        for _ in range(55): self.add(pain_score=90, published_at=self.now - timedelta(days=2))
        for _ in range(55): self.add(pain_score=80, published_at=self.now)
        self.db.commit()
        found = []
        params = dict(pain_only=True)
        while True:
            rows = self.get('entries', **params)
            found += [r['id'] for r in rows]
            if len(rows) < 50: break
            last = rows[-1]
            params.update(before=last['published_at'], before_id=last['id'], before_score=last['pain_score'])
        self.assertEqual(len(found), 110)
        self.assertEqual(len(set(found)), 110)

    def test_partial_legacy_translation_is_completed_with_title(self):
        entry = self.add(content_text='English body ' * 500, translation='旧的部分译文')
        self.db.commit()
        self.assertTrue(self.get(f'entries/{entry.id}')['translation_is_partial'])
        with patch('app.api.routes.translate', side_effect=lambda text, *args, **kwargs: '译文' + text) as call:
            response = self.client.post(f'/api/entries/{entry.id}/translate')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertFalse(response.json()['translation_is_partial'])
            self.assertEqual(call.call_args_list[0].args[0], entry.content_text.strip())
            self.assertEqual(call.call_count, 2)
            self.client.post(f'/api/entries/{entry.id}/translate')
            self.assertEqual(call.call_count, 2)
        self.db.refresh(entry)
        self.assertEqual(entry.translation_source_chars, len(entry.content_text.strip()))
        self.assertEqual(entry.translation_target_lang, 'zh-CN')
        self.assertIsNotNone(entry.translated_at)

    def test_explicit_target_does_not_replace_default_cache(self):
        entry = self.add(translation='中文缓存', title_translated='中文标题', translation_target_lang='zh-CN', translation_source_chars=100)
        self.db.commit()
        with patch('app.api.routes.translate', return_value='日本語'):
            response = self.client.post(f'/api/entries/{entry.id}/translate?target=ja')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['translation_target_lang'], 'ja')
        self.db.refresh(entry)
        self.assertEqual(entry.translation, '中文缓存')
        self.assertEqual(entry.title_translated, '中文标题')

    def test_html_only_body_is_used_for_display_and_translation(self):
        entry = self.add(content_text=None, content_html='<h2>Heading</h2><p>The actual body.</p><script>ignore me</script>')
        self.db.commit()
        # 段落之间空一行还是只换行都行，要紧的是标题和正文都在、脚本不在。
        lines = lambda text: [line for line in text.splitlines() if line.strip()]
        self.assertEqual(lines(self.get(f'entries/{entry.id}')['content_text']), ['Heading', 'The actual body.'])
        with patch('app.api.routes.translate', return_value='正文译文') as call:
            response = self.client.post(f'/api/entries/{entry.id}/translate')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(lines(call.call_args_list[0].args[0]), ['Heading', 'The actual body.'])

    def test_explicit_target_rebuilds_unknown_legacy_language(self):
        entry = self.add(translation='旧中文译文', title_translated='旧中文标题')
        self.db.commit()
        with patch('app.api.routes.translate', return_value='日本語') as call:
            response = self.client.post(f'/api/entries/{entry.id}/translate?target=ja')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['translation'], '日本語')
            self.assertEqual(call.call_count, 2)
        with patch('app.api.routes.runtime_settings.load', return_value={'translate_provider': 'google', 'translate_target_lang': 'ja'}), patch('app.api.routes.translate', return_value='新しい日本語'):
            response = self.client.post(f'/api/entries/{entry.id}/translate')
            self.assertEqual(response.json()['title_translated'], '新しい日本語')

    def test_background_records_partial_length_and_preserves_identifiers(self):
        entry = self.add(feed=2, title='#3 owner/repo', content_text='Long description ' * 100, page_status='ready')
        self.db.commit()
        with patch('app.services.auto_translate.translate', return_value='翻译内容'), patch('app.services.auto_translate.time.sleep'):
            result = auto_translate.translate_pending(self.db, {'translate_provider': 'google'}, 10, 100)
        self.assertEqual(result['translated'], 1)
        self.assertEqual(entry.title_translated, '#3 owner/repo · 翻译内容')
        self.assertEqual(entry.translation_source_chars, 100)
        self.assertTrue(self.get(f'entries/{entry.id}')['translation_is_partial'])

    def test_fresh_github_entry_waits_for_its_readme_before_translating(self):
        entry = self.add(feed=2, title='#3 owner/repo', content_text='Long description ' * 100)
        self.db.commit()
        with patch('app.services.auto_translate.translate', return_value='翻译内容') as call, patch('app.services.auto_translate.time.sleep'):
            result = auto_translate.translate_pending(self.db, {'translate_provider': 'google'}, 10, 100)
        self.assertEqual(result['translated'], 0)
        self.assertEqual(call.call_count, 0)
        self.assertIsNone(entry.translated_at)


class AiSingleCallTests(unittest.TestCase):
    CONF = {'translate_provider': 'ai', 'translate_model': 'x/y'}

    def test_title_and_body_share_one_ai_call(self):
        with patch('app.services.llm.chat', return_value='<title>标题</title><body>正文第一段</body>') as call:
            title, body = translation.translate_article('A title', 'Body text here.', 'zh-CN', self.CONF, want_title=True)
        self.assertEqual(call.call_count, 1)
        self.assertEqual((title, body), ('标题', '正文第一段'))

    def test_malformed_ai_answer_is_a_failure_not_a_cached_mess(self):
        with patch('app.services.llm.chat', return_value='just text'):
            with self.assertRaises(translation.TranslationUnavailable):
                translation.translate_article('A title', 'Body text here.', 'zh-CN', self.CONF, want_title=True)

    def test_identifier_gloss(self):
        self.assertEqual(auto_translate.identifier_gloss('#4 a/b', '一个好工具\n\nPython · ★ 1,000'), '#4 a/b · 一个好工具')
        self.assertIsNone(auto_translate.identifier_gloss('#4 a/b', 'Python · ★ 1,000'))


class TranslationTests(unittest.TestCase):
    def test_chunks_retain_content_and_paragraphs(self):
        text = ('A complete sentence. ' * 60 + '\n\n') * 4
        chunks = translation._chunks(text)
        self.assertEqual(''.join(chunks), text)
        self.assertTrue(all(0 < len(chunk) <= translation.CHUNK for chunk in chunks))
        with patch('app.services.translate._google_chunk', side_effect=lambda client, chunk, target: chunk):
            self.assertEqual(translation._google(text, 'zh-CN'), text)

    def test_empty_chunk_cannot_silently_truncate_article(self):
        with patch('app.services.translate._google_chunk', return_value=''):
            with self.assertRaises(translation.TranslationUnavailable):
                translation.translate('A long article. ' * 100, conf={'translate_provider': 'google'})

    def test_already_chinese_does_not_call_provider(self):
        with patch('app.services.translate._google') as call:
            self.assertEqual(translation.translate('这是一篇中文文章。', conf={'translate_provider': 'google'}), '这是一篇中文文章。')
            call.assert_not_called()

    def test_ai_fallback_only_for_on_demand_and_can_be_disabled(self):
        conf = {'translate_provider': 'google', 'translate_ai_fallback': True}
        with patch('app.services.translate._google', side_effect=ValueError('blocked')), \
             patch('app.services.llm.available', return_value=True), \
             patch('app.services.translate._ai', return_value='AI 译文') as ai:
            with self.assertRaises(translation.TranslationUnavailable):
                translation.translate('An article', conf=conf)
            ai.assert_not_called()
            self.assertEqual(translation.translate('An article', conf=conf, allow_ai_fallback=True), 'AI 译文')
            self.assertEqual(ai.call_count, 1)
            conf['translate_ai_fallback'] = False
            with self.assertRaises(translation.TranslationUnavailable):
                translation.translate('An article', conf=conf, allow_ai_fallback=True)
            self.assertEqual(ai.call_count, 1)

    def test_ai_translation_has_metered_purpose_and_complete_chunks(self):
        with patch('app.services.llm.chat', return_value='模型译文') as chat:
            self.assertEqual(translation.translate('Some English text', conf={'translate_provider': 'ai'}), '模型译文')
            self.assertEqual(chat.call_args.kwargs['purpose'], 'translation')
            self.assertIn('Some English text', chat.call_args.args[0][1]['content'])

    def test_bad_provider_payload_is_service_error(self):
        for payload in ['', None]:
            with patch('app.services.translate._google', return_value=payload):
                with self.assertRaises(translation.TranslationUnavailable):
                    translation.translate('Some text', conf={'translate_provider': 'google'})
        with patch('app.services.translate._google', side_effect=ValueError('invalid JSON')):
            with self.assertRaises(translation.TranslationUnavailable):
                translation.translate('Some text', conf={'translate_provider': 'google'})


if __name__ == '__main__': unittest.main()
