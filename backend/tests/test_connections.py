"""账号连接（2026-12-05）：采集号权限与全站 X 令牌、按人的唯一性、导入 Cookie、状态字段、登录排队、定时检查挑号。

全在内存 sqlite 里跑，不联网、不开浏览器（browser 模块只测纯函数）。
Run: python -m unittest tests.test_connections -v
"""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("INFOHUB_SECRET_KEY", "test-connections-key")

from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.api import accounts as accounts_api  # noqa: E402
from app.api.auth import require_access, router as auth_router  # noqa: E402
from app.db import get_db  # noqa: E402
from app.models import AppSetting, Base, Membership, OpsRequest, SocialAccount, User  # noqa: E402
from app.modules.browser import login as login_mod  # noqa: E402
from app.modules.browser import platforms  # noqa: E402
from app.modules.browser.worker import due_for_health  # noqa: E402
from app.services import accounts as svc  # noqa: E402
from app.services import auth, billing, cookie_import, runtime_settings, vault  # noqa: E402

TOKEN = "0123456789abcdef0123456789abcdef01234567"


class Base_(unittest.TestCase):
    def setUp(self):
        vault._fernet.cache_clear()
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.conf = {f.key: f.default for f in runtime_settings.EDITABLE}
        self.saved: dict = {}

        def save(db, updates):
            self.saved.update(updates)
            self.conf.update(updates)
            return self.conf

        for target, kw in ((runtime_settings, {"side_effect": lambda *a, **k: self.conf}),):
            p = patch.object(target, "load", **kw)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(runtime_settings, "save", side_effect=save)
        p.start()
        self.addCleanup(p.stop)
        self.admin = self.user("admin", role="admin")
        self.alice = self.user("alice", creator=True)
        self.bob = self.user("bob", creator=True)
        self.free = self.user("free")
        lookup = patch.object(auth, "user_for_session",
                              side_effect=lambda db, c: db.get(User, int(c[1:])) if c and c.startswith("u") else None)
        lookup.start()
        self.addCleanup(lookup.stop)
        app = FastAPI()
        app.include_router(auth_router, prefix="/api")
        app.include_router(accounts_api.router, prefix="/api", dependencies=[Depends(require_access)])
        app.dependency_overrides[get_db] = lambda: self.db
        self.app = app
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def user(self, name, role="member", creator=False) -> int:
        u = User(username=name, password_hash=auth.hash_password("password123"), role=role)
        self.db.add(u)
        self.db.commit()
        if creator:
            billing.extend(self.db, u.id, days=30, kind="grant", ref=f"test-{name}")
            self.db.commit()
        return u.id

    def as_(self, uid) -> TestClient:
        return TestClient(self.app, cookies={auth.COOKIE: f"u{uid}"})

    def x_state(self, token=TOKEN) -> dict:
        return {"cookies": [{"name": "auth_token", "value": token, "domain": ".x.com", "path": "/"}], "origins": []}


class SecurityTests(Base_):
    def test_members_cannot_create_collect_accounts(self):
        a = self.as_(self.alice)
        for body in ({"platform": "x", "key": "main"}, {"platform": "douyin", "key": "radar"},
                     {"platform": "douyin", "key": "s1", "purpose": "collect"}):
            r = a.post("/api/accounts", json=body)
            self.assertEqual(r.status_code, 403, (body, r.text))
        self.assertEqual(self.db.query(SocialAccount).count(), 0)
        # 免费用户连发布号都建不了（创作者接口）。
        self.assertEqual(self.as_(self.free).post("/api/accounts", json={"platform": "douyin"}).status_code, 402)
        # 管理员可以。
        r = self.as_(self.admin).post("/api/accounts", json={"platform": "x", "key": "main"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["purpose"], "collect")

    def test_member_cannot_login_legacy_collect_account(self):
        # 修复之前成员建下的 X 号：登录、检查、导入都 403，不排任何浏览器动作。
        legacy = SocialAccount(platform="x", key="mine", owner_id=self.alice, purpose="collect")
        self.db.add(legacy)
        self.db.commit()
        a = self.as_(self.alice)
        self.assertEqual(a.post(f"/api/accounts/{legacy.id}/login").status_code, 403)
        self.assertEqual(a.post(f"/api/accounts/{legacy.id}/check").status_code, 403)
        self.assertEqual(a.post(f"/api/accounts/{legacy.id}/cookies", json={"text": TOKEN}).status_code, 403)
        self.assertEqual(self.db.query(OpsRequest).count(), 0)

    def test_only_admin_x_collect_account_writes_global_token(self):
        member_x = SocialAccount(platform="x", key="m", owner_id=self.alice, purpose="collect")
        admin_x = SocialAccount(platform="x", key="main", owner_id=None, purpose="collect")
        admin2_x = SocialAccount(platform="x", key="two", owner_id=self.admin, purpose="collect")
        self.db.add_all([member_x, admin_x, admin2_x])
        self.db.commit()
        self.assertFalse(svc.writes_global_credentials(self.db, member_x))
        self.assertTrue(svc.writes_global_credentials(self.db, admin_x))
        self.assertTrue(svc.writes_global_credentials(self.db, admin2_x))
        self.assertFalse(login_mod.publish_global_token(self.db, member_x, self.x_state("a" * 40), True))
        self.assertNotIn("x_search_auth_token", self.saved)
        self.assertFalse(login_mod.publish_global_token(self.db, admin_x, self.x_state(), False))
        self.assertNotIn("x_search_auth_token", self.saved)
        self.assertTrue(login_mod.publish_global_token(self.db, admin_x, self.x_state(), True))
        self.assertEqual(self.saved["x_search_auth_token"], TOKEN)

    def test_finish_does_not_write_token_for_member(self):
        """跑一遍 LoginSession._finish（检查打桩）：成员的号存了登录态，但全站令牌没动。"""
        import asyncio
        from contextlib import contextmanager

        acc = SocialAccount(platform="x", key="m", owner_id=self.alice, purpose="collect")
        self.db.add(acc)
        self.db.commit()

        @contextmanager
        def scope():
            yield self.db
            self.db.commit()

        async def ok_check(state):
            return True, "ok"

        fake = platforms.Platform("x", "X", "collect", "", (), ok_check, ok_check)
        with tempfile.TemporaryDirectory() as tmp, patch.object(login_mod, "session_scope", scope), \
                patch.object(login_mod, "LOGINS", Path(tmp)), patch.object(platforms, "for_account", return_value=fake):
            asyncio.run(login_mod.LoginSession(acc.id, "x", "m", "collect")._finish(self.x_state()))
        self.db.refresh(acc)
        self.assertTrue(acc.session_enc)
        self.assertEqual(acc.status, "connected")
        self.assertNotIn("x_search_auth_token", self.saved)


class PurposeTests(Base_):
    def test_two_users_each_have_douyin_main(self):
        for uid in (self.alice, self.bob):
            r = self.as_(uid).post("/api/accounts", json={"platform": "douyin", "key": "main"})
            self.assertEqual(r.status_code, 201, r.text)
            self.assertEqual(r.json()["purpose"], "publish")
        self.assertEqual(self.as_(self.alice).post("/api/accounts", json={"platform": "douyin", "key": "main"}).status_code, 409)
        admin = self.as_(self.admin)
        self.assertEqual(admin.post("/api/accounts", json={"platform": "douyin", "key": "main"}).status_code, 201)
        # 同一个人、同一个平台、标识一样但用途不同：可以并存。
        self.assertEqual(admin.post("/api/accounts", json={"platform": "douyin", "key": "radar"}).status_code, 201)
        self.assertEqual(admin.post("/api/accounts", json={"platform": "douyin", "key": "main"}).status_code, 409)
        rows = self.db.query(SocialAccount).filter_by(platform="douyin", key="main").all()
        self.assertEqual(len(rows), 3)
        # 每个人只看得到自己的。
        mine = self.as_(self.alice).get("/api/accounts").json()["accounts"]
        self.assertEqual([a["owner_id"] for a in mine], [self.alice])

    def test_database_enforces_uniqueness_per_owner(self):
        self.db.add_all([SocialAccount(platform="douyin", key="main", owner_id=None),
                         SocialAccount(platform="douyin", key="main", owner_id=None)])
        with self.assertRaises(IntegrityError):
            self.db.commit()
        self.db.rollback()
        self.db.add_all([SocialAccount(platform="douyin", key="main", owner_id=self.alice),
                         SocialAccount(platform="douyin", key="main", owner_id=self.bob),
                         SocialAccount(platform="douyin", key="main", owner_id=self.bob, purpose="collect")])
        self.db.commit()

    def test_status_fields_in_api_output_and_scopes(self):
        admin = self.as_(self.admin)
        x = admin.post("/api/accounts", json={"platform": "x", "key": "main"}).json()
        pub = admin.post("/api/accounts", json={"platform": "weibo"}).json()
        for a in (x, pub):
            for field in ("purpose", "status", "last_checked_at", "last_error", "login_only", "media"):
                self.assertIn(field, a)
            self.assertEqual(a["status"], "never")
        self.assertTrue(pub["login_only"])
        self.assertEqual(pub["purpose"], "publish")
        collect = admin.get("/api/accounts?scope=collect").json()
        self.assertEqual([a["id"] for a in collect["accounts"]], [x["id"]])
        self.assertIn("douyin", [p["id"] for p in collect["platforms"]])
        publish = admin.get("/api/accounts").json()
        self.assertEqual([a["id"] for a in publish["accounts"] if a["platform"] in ("x", "weibo")], [pub["id"]])
        self.assertNotIn("channels", [p["id"] for p in publish["platforms"]])  # 稿件台只认能发的平台
        self.assertIn("channels", [p["id"] for p in admin.get("/api/accounts?with_login=true").json()["platforms"]])
        picked = admin.post("/api/accounts/route", json={"platforms": ["weibo", "douyin"]}).json()["accounts"]
        self.assertEqual(list(picked), ["douyin"])
        # 状态跟着检查结果走。
        acc = self.db.get(SocialAccount, x["id"])
        acc.session_enc = vault.encrypt_json(self.x_state())
        svc.record_check(acc, True, "ok")
        self.db.commit()
        out = admin.get("/api/accounts?scope=collect").json()["accounts"][0]
        self.assertEqual(out["status"], "connected")
        self.assertIsNotNone(out["last_checked_at"])
        svc.record_check(acc, None, "网络抖了")  # 没查出来不把「已连接」冲掉
        self.assertEqual(acc.status, "connected")
        svc.record_check(acc, False, "掉线了")
        self.assertEqual((acc.status, acc.last_error), ("expired", "掉线了"))

    def test_collect_accounts_never_route_to_publish(self):
        self.db.add_all([SocialAccount(platform="douyin", key="s", purpose="collect", is_default=True),
                         SocialAccount(platform="douyin", key="main", purpose="publish")])
        self.db.commit()
        picked = svc.route(self.db, self.conf, title="t", platforms=["douyin"])
        self.assertEqual(picked["douyin"]["key"], "main")

    def test_mark_collect_expired_only_admin_matching(self):
        a = SocialAccount(platform="x", key="main", purpose="collect", session_enc=vault.encrypt_json(self.x_state()),
                          status="connected")
        b = SocialAccount(platform="x", key="other", purpose="collect",
                          session_enc=vault.encrypt_json(self.x_state("b" * 40)), status="connected")
        m = SocialAccount(platform="x", key="m", purpose="collect", owner_id=self.alice,
                          session_enc=vault.encrypt_json(self.x_state()), status="connected")
        self.db.add_all([a, b, m])
        self.db.commit()
        same = lambda acc: any(c["value"] == TOKEN for c in vault.decrypt_json(acc.session_enc)["cookies"])  # noqa: E731
        self.assertEqual(svc.mark_collect_expired(self.db, "x", "401", matches=same), 1)
        self.assertEqual((a.status, b.status, m.status), ("expired", "connected", "connected"))


class CookieImportTests(Base_):
    def test_json_export_normalised(self):
        raw = json.dumps([
            {"domain": ".douyin.com", "expirationDate": 1893456000.5, "hostOnly": False, "httpOnly": True, "name": "sessionid",
             "path": "/", "sameSite": "no_restriction", "secure": True, "session": False, "storeId": "0", "value": "abc"},
            {"domain": "www.douyin.com", "hostOnly": True, "name": "ttwid", "path": "/", "sameSite": "unspecified",
             "secure": False, "session": True, "value": "t"},
            {"domain": ".evil.com", "name": "steal", "value": "x"},
        ])
        out = cookie_import.to_storage_state(raw, "douyin")
        self.assertEqual((out["imported"], out["skipped"], out["format"]), (2, 1, "json"))
        sid = next(c for c in out["state"]["cookies"] if c["name"] == "sessionid")
        self.assertEqual(sid, {"name": "sessionid", "value": "abc", "domain": ".douyin.com", "path": "/",
                               "expires": 1893456000.5, "httpOnly": True, "secure": True, "sameSite": "None"})
        tt = next(c for c in out["state"]["cookies"] if c["name"] == "ttwid")
        self.assertEqual((tt["expires"], tt["sameSite"]), (-1.0, "Lax"))
        self.assertEqual(out["state"]["origins"], [])

    def test_netscape_cookies_txt(self):
        raw = ("# Netscape HTTP Cookie File\n"
               ".bilibili.com\tTRUE\t/\tTRUE\t1893456000\tSESSDATA\tsess%2C1\n"
               "#HttpOnly_.bilibili.com\tTRUE\t/\tFALSE\t0\tbili_jct\tjct\n"
               "www.google.com\tFALSE\t/\tFALSE\t0\tNID\tg\n")
        out = cookie_import.to_storage_state(raw, "bilibili")
        self.assertEqual((out["imported"], out["skipped"], out["format"]), (2, 1, "netscape"))
        jct = next(c for c in out["state"]["cookies"] if c["name"] == "bili_jct")
        self.assertTrue(jct["httpOnly"])
        self.assertEqual(jct["expires"], -1.0)

    def test_x_auth_token_and_header(self):
        out = cookie_import.to_storage_state(TOKEN.upper(), "x", ct0="ct0value")
        names = {c["name"]: c for c in out["state"]["cookies"]}
        self.assertEqual(names["auth_token"]["value"], TOKEN)
        self.assertEqual(names["auth_token"]["domain"], ".x.com")
        self.assertEqual(names["ct0"]["value"], "ct0value")
        self.assertEqual(platforms.x_auth_token(out["state"]), TOKEN)
        hdr = cookie_import.to_storage_state(f"auth_token={TOKEN}; ct0=abc; lang=en", "x")
        self.assertEqual(hdr["format"], "header")
        self.assertEqual(hdr["imported"], 3)

    def test_domain_validation_and_errors(self):
        bad = json.dumps([{"domain": ".douyin.com", "name": "sessionid", "value": "1"}])
        with self.assertRaises(cookie_import.CookieImportError):
            cookie_import.to_storage_state(bad, "xiaohongshu")  # 全是别的平台的
        with self.assertRaises(cookie_import.CookieImportError):
            cookie_import.to_storage_state("[]", "douyin")
        with self.assertRaises(cookie_import.CookieImportError):
            cookie_import.to_storage_state("lang=en", "x")  # 没有 auth_token
        with self.assertRaises(cookie_import.CookieImportError):
            cookie_import.to_storage_state("not cookies at all", "douyin")
        self.assertFalse(cookie_import.domain_ok("notx.com", "x"))
        self.assertTrue(cookie_import.domain_ok(".twitter.com", "x"))
        self.assertFalse(cookie_import.domain_ok("douyin.com.evil.io", "douyin"))

    def test_import_endpoint_encrypts_and_queues_check(self):
        a = self.as_(self.alice)
        acc = a.post("/api/accounts", json={"platform": "douyin", "key": "main"}).json()
        raw = json.dumps([{"domain": ".douyin.com", "name": "sessionid", "value": "secret-value"}])
        r = a.post(f"/api/accounts/{acc['id']}/cookies", json={"text": raw})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertNotIn("secret-value", r.text)
        self.assertEqual(body["imported"], 1)
        self.assertEqual(body["account"]["status"], "unknown")
        self.assertTrue(body["account"]["has_session"])
        row = self.db.get(SocialAccount, acc["id"])
        self.assertNotIn("secret-value", row.session_enc)
        self.assertEqual(vault.decrypt_json(row.session_enc)["cookies"][0]["value"], "secret-value")
        op = self.db.execute(select(OpsRequest)).scalar_one()
        self.assertEqual(op.action, "account_check")
        self.assertEqual(a.post(f"/api/accounts/{acc['id']}/cookies", json={"text": "[]"}).status_code, 400)
        # 别人的号：404。
        self.assertEqual(self.as_(self.bob).post(f"/api/accounts/{acc['id']}/cookies", json={"text": raw}).status_code, 404)
        # 退出：登录态删掉，状态回到未连接。
        out = a.post(f"/api/accounts/{acc['id']}/logout").json()
        self.assertEqual((out["status"], out["has_session"]), ("never", False))

    def test_admin_logout_clears_matching_global_token(self):
        admin = self.as_(self.admin)
        acc = admin.post("/api/accounts", json={"platform": "x", "key": "main"}).json()
        admin.post(f"/api/accounts/{acc['id']}/cookies", json={"text": TOKEN})
        self.conf["x_search_auth_token"] = TOKEN
        admin.post(f"/api/accounts/{acc['id']}/logout")
        self.assertEqual(self.saved.get("x_search_auth_token"), "")


class LoginFilesTests(Base_):
    def test_qr_endpoint_and_state(self):
        a = self.as_(self.alice)
        acc = a.post("/api/accounts", json={"platform": "douyin", "key": "main"}).json()
        with tempfile.TemporaryDirectory() as tmp, patch.object(accounts_api, "LOGINS", Path(tmp)):
            name = svc.login_basename(acc["id"], "douyin", "main")
            self.assertEqual(a.get(f"/api/accounts/{acc['id']}/login/qr.jpg").status_code, 404)
            (Path(tmp) / f"{name}.json").write_text(json.dumps({"state": "queued", "position": 2}))
            (Path(tmp) / f"{name}.qr.jpg").write_bytes(b"\xff\xd8jpeg")
            st = a.get(f"/api/accounts/{acc['id']}/login").json()
            self.assertEqual((st["state"], st["position"], st["qr"]), ("queued", 2, True))
            r = a.get(f"/api/accounts/{acc['id']}/login/qr.jpg")
            self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/jpeg"))
            self.assertEqual(self.as_(self.bob).get(f"/api/accounts/{acc['id']}/login/qr.jpg").status_code, 404)

    def test_login_names_include_account_id(self):
        self.assertNotEqual(svc.login_basename(1, "douyin", "main"), svc.login_basename(2, "douyin", "main"))


class WorkerLogicTests(unittest.TestCase):
    def test_login_gate_queue_positions(self):
        g = login_mod.LoginGate()
        self.assertEqual(g.try_enter(1, 2), 0)
        self.assertEqual(g.try_enter(2, 2), 0)
        self.assertEqual(g.try_enter(3, 2), 1)
        self.assertEqual(g.try_enter(4, 2), 2)
        self.assertEqual(g.try_enter(4, 2), 2)  # 再问一次位置不变
        g.leave(1)
        self.assertEqual(g.try_enter(4, 2), 2)  # 3 还排在前面
        self.assertEqual(g.try_enter(3, 2), 0)
        self.assertEqual(g.try_enter(4, 2), 1)
        g.leave(3)  # 取消也走 leave
        self.assertEqual(g.try_enter(4, 2), 0)

    def test_due_for_health(self):
        now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
        mk = lambda i, last, sess=True: SocialAccount(id=i, platform="douyin", key=f"k{i}",  # noqa: E731
                                                      session_enc="x" if sess else None, last_checked_at=last)
        rows = [mk(1, now - timedelta(hours=1)), mk(2, now - timedelta(hours=20)), mk(3, None), mk(4, None, sess=False),
                mk(5, now - timedelta(hours=13)), mk(6, now - timedelta(days=3))]
        self.assertEqual([a.id for a in due_for_health(rows, now, 12, busy={5})], [3, 6, 2])
        self.assertEqual(due_for_health(rows, now, 0, set()), [])

    def test_x_verdict_and_weibo_verdict(self):
        self.assertEqual(platforms.x_verdict("https://x.com/home", True)[0], True)
        self.assertEqual(platforms.x_verdict("https://x.com/i/flow/login?redirect_after_login=%2Fhome", False)[0], False)
        self.assertEqual(platforms.x_verdict("https://x.com/account/access", False)[0], False)
        self.assertIsNone(platforms.x_verdict("https://x.com/home", False)[0])
        self.assertEqual(platforms.weibo_verdict({"ok": 1})[0], True)
        self.assertEqual(platforms.weibo_verdict({"ok": -100})[0], False)
        self.assertIsNone(platforms.weibo_verdict("x")[0])

    def test_new_platforms_registered(self):
        for pid in ("weibo", "channels"):
            p = platforms.get(pid)
            self.assertTrue(p.login_only and p.qr and p.login_url.startswith("https://"))
            self.assertIn(pid, svc.LOGIN_ONLY_PLATFORMS)
            self.assertIn(pid, cookie_import.PLATFORM_DOMAINS)
        self.assertEqual(platforms.get("x").qr, ())
        # 采集号走 www 站（不管标识叫什么）。
        self.assertNotEqual(platforms.for_account("douyin", "s1", "collect").login_url, platforms.get("douyin").login_url)
        self.assertEqual(platforms.for_account("douyin", "main", "publish").login_url, platforms.get("douyin").login_url)


if __name__ == "__main__":
    unittest.main()
