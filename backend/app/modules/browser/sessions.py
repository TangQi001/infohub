"""平台登录态：加密存在 social_accounts.session_enc（services/vault.py）。

storage_state 就是 Playwright 的 {"cookies": [...], "origins": [...]}；B 站另一种格式（biliup 的
{"cookie_info": {"cookies": [...]}, "token_info": {...}}）原样存，用的时候 publish/video/bilibili.py 认得两种。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import SocialAccount
from ...services import vault

log = logging.getLogger(__name__)


def load_state(acc: SocialAccount) -> dict | None:
    state = vault.decrypt_json(acc.session_enc)
    return state if isinstance(state, dict) else None


def save_state(acc: SocialAccount, state: dict) -> None:
    acc.session_enc = vault.encrypt_json(state)
    acc.session_at = datetime.now(timezone.utc)


def clear_state(acc: SocialAccount) -> None:
    acc.session_enc = None
    acc.session_at = None
    acc.logged_in = False
    acc.status = "never"


def import_legacy_cookies(db: Session, root: Path) -> list[str]:
    """把老的 social-auto-upload cookie 目录（<平台>_<key>.json）导进保险箱。只导还没有登录态的号；调用方提交。

    browser 容器里这个目录是只读挂进来的（compose 的 SAU_COOKIES），导完就不再读它。
    """
    done: list[str] = []
    if not root.is_dir():
        return done
    for acc in db.execute(select(SocialAccount)).scalars():
        if acc.session_enc:
            continue
        f = root / f"{acc.platform}_{acc.key}.json"
        if not f.is_file():
            continue
        try:
            state = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("legacy cookie %s unreadable: %s", f.name, exc)
            continue
        if isinstance(state, dict):
            save_state(acc, state)
            done.append(f"{acc.platform}/{acc.key}")
    db.flush()
    return done


def import_xhs_mcp(db: Session, path: Path) -> str | None:
    """把 xiaohongshu-mcp 的登录（cookies.json，go-rod 的 cookie 格式）导成小红书的搜索号（key=radar）。

    需求雷达原来就是拿这个号搜的；只在还没有 xiaohongshu/radar 这个号、或它还没有登录态时导一次。调用方提交。
    """
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("xhs-mcp cookies unreadable: %s", exc)
        return None
    items = raw.get("cookies") if isinstance(raw, dict) else raw
    if not isinstance(items, list) or not items:
        return None
    acc = db.execute(select(SocialAccount).where(SocialAccount.platform == "xiaohongshu", SocialAccount.key == "radar",
                                                  SocialAccount.owner_id.is_(None))).scalars().first()
    if acc is not None and acc.session_enc:
        return None
    if acc is None:
        acc = SocialAccount(platform="xiaohongshu", key="radar", name="搜索号", purpose="collect",
                            note="需求雷达搜小红书用的号（从 xiaohongshu-mcp 搬过来）。不参与发布。", auto=False)
        db.add(acc)
    cookies = []
    for c in items:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        ss = c.get("sameSite") or ""
        cookies.append({
            "name": c["name"], "value": c.get("value", ""), "domain": c.get("domain", ".xiaohongshu.com"),
            "path": c.get("path") or "/",
            "expires": -1 if c.get("session") or not c.get("expires") else float(c["expires"]),
            "httpOnly": bool(c.get("httpOnly")), "secure": bool(c.get("secure")),
            "sameSite": ss if ss in ("Strict", "Lax", "None") else "Lax",
        })
    save_state(acc, {"cookies": cookies, "origins": []})
    db.flush()
    return "xiaohongshu/radar"
