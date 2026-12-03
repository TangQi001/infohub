import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import app_update
from app.services import auth


class AppUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        patcher = patch.object(app_update, "APK_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        app_update._checked.clear()
        api = FastAPI()
        api.include_router(app_update.router, prefix="/api")
        self.client = TestClient(api)
        self.body = b"PK\x03\x04 pretend apk bytes"

    def publish(self, **over):
        (self.dir / "infohub-1.2.0.apk").write_bytes(self.body)
        manifest = {"version_code": 3, "version_name": "1.2.0", "file": "infohub-1.2.0.apk", "size": len(self.body),
                    "sha256": hashlib.sha256(self.body).hexdigest(), "notes": "修复若干问题"} | over
        (self.dir / "latest.json").write_text(json.dumps(manifest), "utf-8")

    def test_nothing_published_is_404(self):
        self.assertEqual(self.client.get("/api/app/android/latest").status_code, 404)
        self.assertEqual(self.client.get("/api/app/android/download").status_code, 404)

    def test_latest_and_download_roundtrip(self):
        self.publish()
        info = self.client.get("/api/app/android/latest").json()
        self.assertEqual((info["version_code"], info["version_name"], info["notes"]), (3, "1.2.0", "修复若干问题"))
        self.assertNotIn("file", info)
        res = self.client.get("/api/app/android/download")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.content, self.body)
        self.assertEqual(res.headers["content-type"], "application/vnd.android.package-archive")

    def test_tampered_or_truncated_apk_is_refused(self):
        self.publish()
        self.assertEqual(self.client.get("/api/app/android/latest").status_code, 200)
        (self.dir / "infohub-1.2.0.apk").write_bytes(b"x" * len(self.body))  # same size, different bytes
        self.assertEqual(self.client.get("/api/app/android/download").status_code, 409)
        (self.dir / "infohub-1.2.0.apk").write_bytes(self.body[:5])
        self.assertEqual(self.client.get("/api/app/android/latest").status_code, 409)

    def test_manifest_cannot_point_outside_the_apk_directory(self):
        (self.dir.parent / "infohub-evil.apk").write_bytes(self.body)
        for bad in ("../infohub-evil.apk", "/etc/passwd", "sub/infohub-1.apk", "evil.apk", "infohub-1.2.0.apk/../x"):
            self.publish(file=bad)
            self.assertEqual(self.client.get("/api/app/android/download").status_code, 409, bad)

    def test_malformed_manifest_is_a_clean_error(self):
        (self.dir / "latest.json").write_text("{not json", "utf-8")
        self.assertEqual(self.client.get("/api/app/android/latest").status_code, 404)
        self.publish(version_code="3")
        self.assertEqual(self.client.get("/api/app/android/latest").status_code, 409)
        self.publish(sha256="zz")
        self.assertEqual(self.client.get("/api/app/android/latest").status_code, 409)

    def test_members_may_update_but_the_routes_still_need_login(self):
        self.assertIn(("GET", "/api/app/android/latest"), auth.MEMBER_ROUTES)
        self.assertIn(("GET", "/api/app/android/download"), auth.MEMBER_ROUTES)


if __name__ == "__main__":
    unittest.main()
