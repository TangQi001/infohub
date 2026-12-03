"""Update manifest and download for the Android app (android/build.sh publishes both).

The build script writes `latest.json` next to the APK in INFOHUB_STORE/apk, which
the api container mounts read-only at /data/apk. Every request re-checks the file
against the manifest (size, then SHA-256 cached per mtime), so a half-copied or
swapped APK is refused instead of being handed to phones.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter(prefix="/app/android", tags=["app"])

APK_DIR = Path(os.environ.get("INFOHUB_APK_DIR", "/data/apk"))
NAME_RE = re.compile(r"^infohub-[0-9A-Za-z][0-9A-Za-z._-]*\.apk$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_checked: dict[tuple[str, int, int], str] = {}


def _sha256(path: Path) -> str:
    stat = path.stat()
    key = (path.name, stat.st_size, stat.st_mtime_ns)
    if key not in _checked:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        _checked.clear()
        _checked[key] = digest.hexdigest()
    return _checked[key]


def _release() -> tuple[dict, Path]:
    try:
        data = json.loads((APK_DIR / "latest.json").read_text("utf-8"))
        code, name, size, sha, file = data["version_code"], data["version_name"], data["size"], data["sha256"], data["file"]
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(404, "还没有发布安卓安装包") from None
    if not (isinstance(code, int) and isinstance(size, int) and isinstance(name, str) and isinstance(file, str)
            and NAME_RE.match(file) and isinstance(sha, str) and SHA_RE.match(sha)):
        raise HTTPException(409, "安装包清单格式不对")
    path = APK_DIR / file
    if not path.is_file() or path.stat().st_size != size or _sha256(path) != sha:
        raise HTTPException(409, "安装包与清单不一致，请重新构建")
    return data, path


@router.get("/latest")
def latest() -> dict:
    data, _ = _release()
    return {
        "version_code": data["version_code"],
        "version_name": data["version_name"],
        "size": data["size"],
        "sha256": data["sha256"],
        "notes": str(data.get("notes") or "")[:2000],
    }


@router.get("/download")
def download() -> FileResponse:
    _, path = _release()
    return FileResponse(path, media_type="application/vnd.android.package-archive", filename=path.name)
