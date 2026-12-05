"""订阅入口（2026-12-05）：OPML 导入导出、订阅包、网址预览、rss 添加前校验、目录的 needs_config。

内存 sqlite，不联网（抓取全部 mock）。
Run: python -m unittest tests.test_opml_presets
"""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import catalog, opml as opml_api, routes
from app.api.auth import require_access, router as auth_router
from app.db import get_db
from app.models import Base, Feed, FeedKind, FeedSubscription, Folder, User
from app.services import auth, opml, presets, runtime_settings
from app.services.webpages import Document, PageFetchError


def rss(n=6, title="Example Blog"):
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    items = "".join(
        f"<item><title>Post {i}</title><link>https://example.org/p/{i}</link>"
        f"<pubDate>{(now - timedelta(days=i)).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate></item>"
        for i in range(n))
    return (f'<?xml version="1.0"?><rss version="2.0"><channel><title>{title}</title>'
            f"<link>https://example.org/</link>{items}</channel></rss>")


ATOM = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>owner/repo releases</title>'
        '<entry><title>v1.0</title><link href="https://github.com/owner/repo/releases/tag/v1.0"/>'
        '<updated>2026-11-30T00:00:00Z</updated></entry></feed>')
HTML = ('<html><head><title>Example</title><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head>'
        '<body>hi</body></html>')

OPML = """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0"><head><title>mine</title></head><body>
  <outline text="科技" title="科技">
    <outline type="rss" text="A" xmlUrl="https://a.example/feed.xml" htmlUrl="https://a.example/"/>
    <outline type="rss" text="B" xmlUrl="https://b.example/rss"/>
  </outline>
  <outline text="AI">
    <outline text="嵌套">
      <outline type="rss" text="C" xmlUrl="https://c.example/atom.xml"/>
    </outline>
    <outline type="rss" text="A again" xmlUrl="https://a.example/feed.xml"/>
  </outline>
  <outline type="rss" text="D" xmlUrl="https://d.example/feed"/>
  <outline type="rss" text="Bad" xmlUrl="ftp://bad.example/feed"/>
  <outline type="rss" text="Local" xmlUrl="http://localhost/feed"/>
</body></opml>"""


class Base_(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.conf = {f.key: f.default for f in runtime_settings.EDITABLE}
        self.conf.update({"plan_free_max_feeds": 3, "plan_free_ai_daily": 2})
        p = patch.object(runtime_settings, "load", side_effect=lambda *a, **k: self.conf)
        p.start()
        self.addCleanup(p.stop)
        self.admin = self.user("admin", role="admin")
        self.alice = self.user("alice")
        self.bob = self.user("bob")
        lookup = patch.object(auth, "user_for_session",
                              side_effect=lambda db, c: db.get(User, int(c[1:])) if c and c.startswith("u") else None)
        lookup.start()
        self.addCleanup(lookup.stop)
        for target in ("app.api.routes._initial_feed_fetch", "app.api.routes.initial_fetch_many"):
            m = patch(target)
            m.start()
            self.addCleanup(m.stop)
        app = FastAPI()
        app.include_router(auth_router, prefix="/api")
        # 和 main.py 一样：opml 在 routes 前面，/feeds/export.opml 才不会被 /feeds/{feed_id} 接走。
        for r in (opml_api.router, routes.router, catalog.router):
            app.include_router(r, prefix="/api", dependencies=[Depends(require_access)])
        app.dependency_overrides[get_db] = lambda: self.db
        self.app = app
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def user(self, name, role="member") -> int:
        u = User(username=name, password_hash=auth.hash_password("password123"), role=role)
        self.db.add(u)
        self.db.commit()
        return u.id

    def as_(self, uid) -> TestClient:
        return TestClient(self.app, cookies={auth.COOKIE: f"u{uid}"})

    def subs(self, uid):
        return self.db.execute(
            select(Feed.external_id, FeedSubscription.folder).join(FeedSubscription, FeedSubscription.feed_id == Feed.id)
            .where(FeedSubscription.user_id == uid).order_by(Feed.external_id)).all()


class OpmlTests(Base_):
    def test_import_folders_dedupe_and_bad_urls(self):
        r = self.as_(self.admin).post("/api/feeds/import/opml", json={"xml": OPML})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual((body["added"], body["existing"], body["failed"]), (4, 0, 0))
        self.assertEqual({s["url"] for s in body["skipped"]}, {"ftp://bad.example/feed", "http://localhost/feed"})
        self.assertEqual(dict(self.subs(self.admin)), {
            "https://a.example/feed.xml": "科技", "https://b.example/rss": "科技",
            "https://c.example/atom.xml": "嵌套", "https://d.example/feed": None,
        })
        names = set(self.db.scalars(select(Folder.name).where(Folder.owner_id == self.admin)))
        self.assertEqual(names, {"科技", "嵌套"})
        self.assertEqual(self.db.scalar(select(Feed.title).where(Feed.external_id == "https://a.example/feed.xml")), "A")
        # 再导一次：全是已订阅；源不重复建。
        again = self.as_(self.admin).post("/api/feeds/import/opml", content=OPML.encode(), headers={"Content-Type": "text/xml"})
        self.assertEqual((again.json()["added"], again.json()["existing"]), (0, 4))
        self.assertEqual(self.db.scalar(select(func.count(Feed.id))), 4)
        # 别人导入同样的源：共用 Feed 行。
        self.as_(self.bob).post("/api/feeds/import/opml", json={"xml": OPML})
        self.assertEqual(self.db.scalar(select(func.count(Feed.id))), 4)

    def test_import_stops_at_plan_limit(self):
        r = self.as_(self.alice).post("/api/feeds/import/opml", json={"xml": OPML})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["added"], 3)
        self.assertTrue(body["limit_reached"])
        self.assertIn("https://d.example/feed", {s["url"] for s in body["skipped"]})
        self.assertEqual(len(self.subs(self.alice)), 3)

    def test_doctype_and_garbage_rejected(self):
        bomb = ('<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]>'
                '<opml version="2.0"><body><outline text="&lol2;" xmlUrl="https://x.example/f"/></body></opml>')
        c = self.as_(self.alice)
        r = c.post("/api/feeds/import/opml", json={"xml": bomb})
        self.assertEqual(r.status_code, 422)
        self.assertIn("DOCTYPE", r.json()["detail"])
        self.assertEqual(c.post("/api/feeds/import/opml", json={"xml": "<html><body/></html>"}).status_code, 422)
        self.assertEqual(c.post("/api/feeds/import/opml", json={"xml": "not xml"}).status_code, 422)
        self.assertEqual(c.post("/api/feeds/import/opml", json={"nope": 1}).status_code, 422)
        self.assertEqual(self.subs(self.alice), [])

    def test_export_round_trip(self):
        self.as_(self.admin).post("/api/feeds/import/opml", json={"xml": OPML})
        tw = Feed(kind=FeedKind.twitter, external_id="someone", title="Someone -- on X")
        self.db.add(tw)
        self.db.flush()
        from app.services import tenancy
        tenancy.subscribe(self.db, self.admin, tw, folder="科技")
        self.db.commit()
        r = self.as_(self.admin).get("/api/feeds/export.opml")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("attachment", r.headers["content-disposition"])
        text = r.text
        self.assertIn('xmlUrl="https://a.example/feed.xml"', text)
        self.assertNotIn('xmlUrl="someone"', text)
        self.assertIn("twitter: Someone - on X (someone)", text)  # 非 RSS 进注释，-- 被压掉
        parsed = opml.parse(r.content)
        self.assertEqual({(o.url, o.folder) for o in parsed}, set(self.subs(self.admin)) - {("someone", "科技")})
        # 导出的文件导给 bob：分组一样。
        back = self.as_(self.bob).post("/api/feeds/import/opml", content=r.content, headers={"Content-Type": "text/x-opml"})
        self.assertEqual(back.json()["added"], 3)  # 免费上限 3
        self.assertTrue(set(self.subs(self.bob)) <= set(self.subs(self.admin)))

    def test_export_route_for_member(self):
        r = self.as_(self.alice).get("/api/feeds/export.opml")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(opml.parse(r.content), [])


class PresetTests(Base_):
    def test_presets_listed_and_files_valid(self):
        listed = self.as_(self.alice).get("/api/presets").json()
        self.assertGreaterEqual(len(listed), 5)
        self.assertEqual(listed[0]["name"], "tech-cn")
        for p in listed:
            self.assertTrue(p["title"] and p["description"] and p["folder"] and p["count"] >= 4, p)
            for spec in presets.load(p["name"])["feeds"]:
                FeedKind(spec["kind"])
                if spec["kind"] == "rss":
                    self.assertTrue(spec["external_id"].startswith(("https://", "http://")), spec)

    def test_member_applies_preset_within_limit(self):
        c = self.as_(self.alice)
        r = c.post("/api/presets/ai-ml")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["added"], 3)
        self.assertTrue(body["limit_reached"])
        self.assertNotIn("feed_ids", body)
        self.assertEqual({f for _, f in self.subs(self.alice)}, {"AI"})
        routes.initial_fetch_many.assert_called_once()
        # 再点一次：不重复。
        self.assertEqual(c.post("/api/presets/ai-ml").json()["added"], 0)
        self.assertEqual(c.post("/api/presets/nope").status_code, 404)

    def test_admin_gets_whole_pack_and_shares_feeds(self):
        r = self.as_(self.admin).post("/api/presets/tech-en")
        self.assertEqual(r.json()["added"], len(presets.load("tech-en")["feeds"]))
        self.as_(self.bob).post("/api/presets/tech-en")
        self.assertEqual(self.db.scalar(select(func.count(Feed.id))), len(presets.load("tech-en")["feeds"]))


class PreviewAndValidationTests(Base_):
    def test_preview_feed_url_returns_samples(self):
        with patch("app.services.webpages.discovery.fetch_document",
                   return_value=Document("https://example.org/feed.xml", rss(), "application/rss+xml")):
            r = self.as_(self.alice).post("/api/feeds/preview", json={"url": "example.org/feed.xml"})
        self.assertEqual(r.status_code, 200, r.text)
        c = r.json()["candidates"][0]
        self.assertEqual((c["kind"], c["external_id"], c["title"]), ("rss", "https://example.org/feed.xml", "Example Blog"))
        self.assertEqual(len(c["items"]), 5)
        self.assertEqual(c["items"][0]["title"], "Post 0")
        self.assertTrue(c["items"][0]["published_at"].startswith("2026-12-01"))
        self.assertFalse(c["subscribed"])

    def test_preview_follows_alternate_link_and_marks_subscribed(self):
        def fake(url, timeout=20):
            if url.rstrip("/") == "https://example.org":
                return Document("https://example.org/", HTML)
            if url == "https://example.org/feed.xml":
                return Document(url, rss(2), "application/rss+xml")
            raise PageFetchError("网页不存在（HTTP 404）")
        feed = Feed(kind=FeedKind.rss, external_id="https://example.org/feed.xml", title="x")
        self.db.add(feed)
        self.db.flush()
        from app.services import tenancy
        tenancy.subscribe(self.db, self.alice, feed)
        self.db.commit()
        with patch("app.services.webpages.discovery.fetch_document", side_effect=fake):
            r = self.as_(self.alice).post("/api/feeds/preview", json={"url": "https://example.org"})
        cands = r.json()["candidates"]
        self.assertEqual([c["external_id"] for c in cands], ["https://example.org/feed.xml"])
        self.assertTrue(cands[0]["subscribed"])
        self.assertEqual(len(cands[0]["items"]), 2)

    def test_preview_github_repo(self):
        def fake(url, timeout=20):
            if url.endswith("releases.atom"):
                return Document(url, ATOM, "application/atom+xml")
            raise PageFetchError("网页不存在（HTTP 404）")
        with patch("app.services.feed_preview.fetch_document", side_effect=fake):
            r = self.as_(self.alice).post("/api/feeds/preview", json={"url": "https://github.com/owner/repo/tree/main"})
        cands = r.json()["candidates"]
        self.assertEqual(cands[0]["external_id"], "https://github.com/owner/repo/releases.atom")
        self.assertEqual(cands[0]["title"], "owner/repo · 版本发布")
        self.assertEqual(cands[0]["items"][0]["title"], "v1.0")

    def test_preview_blocks_private_addresses(self):
        r = self.as_(self.alice).post("/api/feeds/preview", json={"url": "http://127.0.0.1/feed"})
        self.assertEqual(r.status_code, 422)

    def test_rss_add_is_validated_once(self):
        c = self.as_(self.alice)
        with patch("app.services.feed_preview.fetch_document",
                   return_value=Document("https://example.org/", HTML)) as fetch:
            r = c.post("/api/feeds", json={"kind": "rss", "external_id": "https://example.org/"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("不是有效的 RSS/Atom 订阅", r.json()["detail"])
        fetch.assert_called_once()
        self.assertEqual(self.db.scalar(select(func.count(Feed.id))), 0)

        with patch("app.services.feed_preview.fetch_document", side_effect=PageFetchError("网页不存在（HTTP 404）")):
            self.assertEqual(c.post("/api/feeds", json={"kind": "rss", "external_id": "https://example.org/gone"}).status_code, 422)
        # 连不上（重试类错误）没法判断：放行，交给采集器。
        with patch("app.services.feed_preview.fetch_document", side_effect=PageFetchError("超时", retryable=True)):
            self.assertEqual(c.post("/api/feeds", json={"kind": "rss", "external_id": "https://slow.example/feed"}).status_code, 201)
        with patch("app.services.feed_preview.fetch_document",
                   return_value=Document("https://example.org/feed.xml", rss(), "application/rss+xml")):
            ok = c.post("/api/feeds", json={"kind": "rss", "external_id": "https://example.org/feed.xml"})
        self.assertEqual(ok.status_code, 201, ok.text)
        # 源已经在了（别人订过）：不再抓。
        with patch("app.services.feed_preview.fetch_document") as fetch:
            again = self.as_(self.bob).post("/api/feeds", json={"kind": "rss", "external_id": "https://example.org/feed.xml"})
        self.assertEqual(again.status_code, 201, again.text)
        fetch.assert_not_called()


class CatalogTests(Base_):
    def test_needs_config_always_present(self):
        body = self.as_(self.alice).get("/api/catalog/feeds", params={"type": "rsshub", "limit": 50}).json()
        self.assertGreater(body["total"], 50)
        self.assertTrue(all(isinstance(e["needs_config"], bool) for e in body["items"]))
        feeds = self.as_(self.alice).get("/api/catalog/feeds", params={"type": "feed", "limit": 5}).json()["items"]
        self.assertTrue(all(e["needs_config"] is False for e in feeds))


if __name__ == "__main__":
    unittest.main()
