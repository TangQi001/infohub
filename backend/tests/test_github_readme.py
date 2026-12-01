import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Entry,Feed,FeedKind
from app.services.webpages import PageFetchError,Document
from app.services.webpages.github import fetch_readme, repository
from app.services.webpages.queue import enqueue,claim


class GitHubReadmeTests(unittest.TestCase):
    def test_repository_matching_rejects_other_sites_and_paths(self):
        self.assertEqual(repository('https://github.com/max-sixty/worktrunk'),'max-sixty/worktrunk')
        for url in ['https://github.com.evil.test/a/b','https://github.com/a/b/issues','file:///a/b','https://x@github.com/a/b']:
            self.assertIsNone(repository(url))

    def test_readme_api_keeps_all_sections_code_tables_and_images(self):
        markup='<h1>Project</h1><p>'+'Full introduction. '*20+'</p><h2>Setup</h2><pre>tool install\ntool run</pre><img src="https://raw.githubusercontent.com/a/b/main/screenshot.png" alt="Screenshot"><table><tr><td>Mode</td><td>Value</td></tr></table><h2>Limitations</h2><p>'+'Real constraints. '*20+'</p>'
        requests=[]
        def handle(request):
            requests.append(request)
            return httpx.Response(200,text=markup)
        with patch('app.services.webpages.github.http_client',return_value=httpx.Client(transport=httpx.MockTransport(handle))):
            article=fetch_readme('https://github.com/a/b')
        self.assertEqual(str(requests[0].url),'https://api.github.com/repos/a/b/readme')
        self.assertEqual(requests[0].headers['accept'],'application/vnd.github.html+json')
        self.assertIn('Real constraints.',article.text);self.assertIn('tool install\ntool run',article.text)
        self.assertIn('<table>',article.html);self.assertIn('screenshot.png',article.html)
        self.assertEqual(article.adapter,'github-readme-v2')

    def test_rate_limit_can_use_public_readme_but_never_navigation(self):
        def client():
            return httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(403)))
        with patch('app.services.webpages.github.http_client',side_effect=lambda **_:client()),patch('app.services.webpages.github.fetch_document',return_value=Document('https://github.com/a/b','<main>'+'Sign in and navigation. '*100+'</main>')):
            with self.assertRaises(PageFetchError):fetch_readme('https://github.com/a/b')
        with patch('app.services.webpages.github.http_client',side_effect=lambda **_:client()),patch('app.services.webpages.github.fetch_document',return_value=Document('https://github.com/a/b','<article class="markdown-body"><p>'+'Full README. '*100+'</p></article>')):
            article=fetch_readme('https://github.com/a/b')
        self.assertIn('Full README.',article.text)

    def test_relative_assets_use_readme_branch_and_directory(self):
        def handle(request):
            if request.headers['accept']=='application/vnd.github.html+json':
                return httpx.Response(200,text='<h1>README</h1><p>'+'正文内容。'*40+'</p><img src="../images/demo.png"><a href="guide.md">Guide</a>')
            return httpx.Response(200,json={'html_url':'https://github.com/a/b/blob/develop/docs/README.md'})
        with patch('app.services.webpages.github.http_client',return_value=httpx.Client(transport=httpx.MockTransport(handle))):
            article=fetch_readme('https://github.com/a/b')
        self.assertIn('https://raw.githubusercontent.com/a/b/develop/images/demo.png',article.html)
        self.assertIn('https://github.com/a/b/blob/develop/docs/guide.md',article.html)

    def test_dedicated_claim_does_not_take_other_sites_or_an_active_lease(self):
        engine=create_engine('sqlite://')
        Feed.__table__.create(engine);Entry.__table__.create(engine)
        with Session(engine) as db:
            github=Feed(kind=FeedKind.github_trending,external_id='daily',title='GitHub')
            rss=Feed(kind=FeedKind.rss,external_id='rss',title='News')
            db.add_all([github,rss]);db.flush()
            one=Entry(feed_id=github.id,external_id='one',title='Repo',url='https://github.com/a/b',published_at=datetime.now(timezone.utc))
            two=Entry(feed_id=rss.id,external_id='two',title='Article',url='https://example.org/article',published_at=datetime.now(timezone.utc))
            db.add_all([one,two]);db.flush();enqueue(db,one);enqueue(db,two);db.commit()
            self.assertIsNone(claim(db,entry_id=two.id,github_only=True))
            self.assertEqual(claim(db,entry_id=one.id,github_only=True).entry_id,one.id);db.commit()
            self.assertIsNone(claim(db,entry_id=one.id,github_only=True))
        engine.dispose()
