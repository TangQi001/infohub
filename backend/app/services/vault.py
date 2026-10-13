"""密钥保险箱（M1，2026-10-10）：平台登录态（storage_state）这类东西加密后才进数据库。

主密钥：环境变量 INFOHUB_SECRET_KEY（任意长度的字符串，派生成 Fernet 密钥）；没给就在数据目录里
生成一个 secret.key（0600），api / worker / browser 三个容器挂的是同一个 /data，读到的是同一把。
**丢了这把钥匙，库里所有平台登录态都解不开**（重新扫码就好，不影响别的数据）。备份时连 secret.key 一起备。

加密用 cryptography 的 Fernet（AES-128-CBC + HMAC-SHA256）。只在需要的容器里装（browser 一定要），
所以这里懒加载：没装的容器 import 这个模块不会报错，真调用才报。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import tempfile
from functools import lru_cache
from pathlib import Path

from ..config import settings

log = logging.getLogger(__name__)
KEY_FILE = Path(settings.data_dir) / "secret.key"


class VaultError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _fernet():
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:  # pragma: no cover - depends on the image
        raise VaultError("这个容器里没装 cryptography，解不了登录态") from exc
    raw = os.environ.get("INFOHUB_SECRET_KEY", "").strip()
    if not raw:
        if KEY_FILE.is_file():
            raw = KEY_FILE.read_text(encoding="utf-8").strip()
        else:
            raw = secrets.token_urlsafe(48)
            KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".secret-", dir=KEY_FILE.parent)
            tmp = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            created = False
            try:
                os.link(tmp, KEY_FILE)  # 两个容器同时首次生成时只有一个赢，输的那个读赢家的
                created = True
            except FileExistsError:
                raw = KEY_FILE.read_text(encoding="utf-8").strip()
            finally:
                tmp.unlink(missing_ok=True)
            if created:
                log.warning("生成了新的保险箱主密钥 %s（备份时连它一起备）", KEY_FILE)
    key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_json(obj: object) -> str:
    return _fernet().encrypt(json.dumps(obj, ensure_ascii=False).encode("utf-8")).decode("ascii")


def decrypt_json(token: str | None) -> object | None:
    if not token:
        return None
    try:
        return json.loads(_fernet().decrypt(token.encode("ascii")).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - InvalidToken, bad JSON: 都当解不开
        raise VaultError(f"登录态解不开（主密钥换过？）：{type(exc).__name__}") from exc
