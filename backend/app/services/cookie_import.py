"""导入 Cookie（2026-12-05，账号连接）：把用户从自己浏览器导出的登录 Cookie 变成 Playwright 的 storage_state。

认这几种（自动识别）：
- JSON 数组：EditThisCookie / Cookie-Editor 导出的（也认 {"cookies": [...]}，也就是 storage_state 本身）；
- Netscape cookies.txt（curl、yt-dlp、「Get cookies.txt」扩展导出的，制表符分隔七列）；
- 请求头那种一行 `a=1; b=2`；
- X 专用：只贴一个 auth_token（40 位十六进制），ct0 可以另给。

只留域名属于这个平台的 Cookie（别的站的一律丢掉，告诉用户丢了几个）；一个都不剩、或者缺了平台必需的那个就报错。
纯函数，不碰数据库、不联网；加密和排检查在 api/accounts.py。
"""
from __future__ import annotations

import json
import re
from typing import Any

MAX_TEXT = 200_000
MAX_COOKIES = 500

# 平台 → 认哪些域名（Cookie 的 domain 去掉开头的点之后，等于它或者以 .它 结尾）。
PLATFORM_DOMAINS: dict[str, tuple[str, ...]] = {
    "x": ("x.com", "twitter.com"),
    "douyin": ("douyin.com",),
    "kuaishou": ("kuaishou.com",),
    "xiaohongshu": ("xiaohongshu.com",),
    "bilibili": ("bilibili.com",),
    "zhihu": ("zhihu.com",),
    "csdn": ("csdn.net",),
    "weibo": ("weibo.com", "weibo.cn", "sina.com.cn"),
    "channels": ("channels.weixin.qq.com", "weixin.qq.com"),
}
# 一行 `a=b` 这种不带域名的，落到哪个域名上。
DEFAULT_DOMAIN: dict[str, str] = {
    "x": ".x.com", "douyin": ".douyin.com", "kuaishou": ".kuaishou.com", "xiaohongshu": ".xiaohongshu.com",
    "bilibili": ".bilibili.com", "zhihu": ".zhihu.com", "csdn": ".csdn.net", "weibo": ".weibo.com",
    "channels": "channels.weixin.qq.com",
}
# 没有它就肯定没登录：早点告诉用户「导错了」，别等检查。
REQUIRED: dict[str, tuple[str, ...]] = {
    "x": ("auth_token",),
    "bilibili": ("SESSDATA",),
    "weibo": ("SUB",),
}
X_TOKEN_RE = re.compile(r"[0-9a-f]{40}")
_SAME_SITE = {"strict": "Strict", "lax": "Lax", "none": "None", "no_restriction": "None"}
_NAME_RE = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,256}")


class CookieImportError(ValueError):
    """用户贴的东西不能用；消息直接给用户看。"""


def domain_ok(domain: str, platform: str) -> bool:
    d = (domain or "").strip().lstrip(".").lower()
    return bool(d) and any(d == s or d.endswith("." + s) for s in PLATFORM_DOMAINS.get(platform, ()))


def _cookie(name: Any, value: Any, domain: Any, *, path: Any = "/", expires: Any = None, http_only: Any = False,
            secure: Any = False, same_site: Any = None) -> dict | None:
    name = str(name or "").strip()
    if not _NAME_RE.fullmatch(name):
        return None
    value = "" if value is None else str(value)
    if len(value) > 8192 or any(ch in value for ch in "\r\n;"):
        return None
    try:
        exp = float(expires) if expires not in (None, "", 0, "0") else -1.0
    except (TypeError, ValueError):
        exp = -1.0
    ss = _SAME_SITE.get(str(same_site or "").strip().lower(), "Lax")
    secure = bool(secure)
    if ss == "None" and not secure:
        ss = "Lax"  # Chromium 不收不带 Secure 的 SameSite=None
    return {
        "name": name, "value": value, "domain": str(domain or "").strip().lower(), "path": str(path or "/") or "/",
        "expires": exp if exp > 0 else -1.0, "httpOnly": bool(http_only), "secure": secure, "sameSite": ss,
    }


def _from_json(items: list, platform: str) -> list[dict]:
    out = []
    for c in items:
        if not isinstance(c, dict):
            continue
        domain = c.get("domain") or c.get("host") or DEFAULT_DOMAIN.get(platform, "")
        if c.get("hostOnly") is False and domain and not str(domain).startswith("."):
            domain = "." + str(domain)
        expires = c.get("expirationDate", c.get("expires", c.get("expiry")))
        if c.get("session") is True:
            expires = None
        row = _cookie(c.get("name"), c.get("value"), domain, path=c.get("path") or "/", expires=expires,
                      http_only=c.get("httpOnly"), secure=c.get("secure"), same_site=c.get("sameSite"))
        if row:
            out.append(row)
    return out


def _from_netscape(text: str) -> list[dict]:
    out = []
    for raw in text.splitlines():
        line = raw.strip("\r\n")
        http_only = False
        if line.startswith("#HttpOnly_"):
            http_only, line = True, line[len("#HttpOnly_"):]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, sub, path, secure, expires, name = parts[:6]
        value = "\t".join(parts[6:])
        if sub.upper() == "TRUE" and not domain.startswith("."):
            domain = "." + domain
        row = _cookie(name, value, domain, path=path, expires=expires, http_only=http_only,
                      secure=secure.upper() == "TRUE")
        if row:
            out.append(row)
    return out


def _from_header(text: str, platform: str) -> list[dict]:
    body = text.strip()
    if body.lower().startswith("cookie:"):
        body = body[7:]
    domain = DEFAULT_DOMAIN.get(platform, "")
    out = []
    for part in re.split(r";\s*|\n", body):
        name, eq, value = part.strip().partition("=")
        if not eq:
            continue
        row = _cookie(name, value.strip().strip('"'), domain, secure=True)
        if row:
            out.append(row)
    return out


def _x_token(token: str, ct0: str | None) -> list[dict]:
    rows = [_cookie("auth_token", token, ".x.com", http_only=True, secure=True, same_site="None")]
    if ct0:
        rows.append(_cookie("ct0", ct0.strip(), ".x.com", secure=True, same_site="Lax"))
    return [r for r in rows if r]


def detect_format(text: str, platform: str) -> str:
    body = text.strip()
    if not body:
        raise CookieImportError("内容是空的")
    if platform == "x" and X_TOKEN_RE.fullmatch(body.lower()):
        return "x_token"
    if body[0] in "[{":
        return "json"
    if "\t" in body or body.startswith("# Netscape") or body.startswith("# HTTP Cookie"):
        return "netscape"
    if "=" in body:
        return "header"
    raise CookieImportError("认不出格式：请粘贴 JSON 数组、cookies.txt 或 `名字=值; 名字=值`")


def to_storage_state(text: str, platform: str, *, ct0: str | None = None) -> dict:
    """解析 + 过滤 + 校验。返回 {"state": storage_state, "imported": n, "skipped": m, "format": ...}。"""
    if platform not in PLATFORM_DOMAINS:
        raise CookieImportError(f"这个平台不支持导入 Cookie：{platform}")
    if len(text) > MAX_TEXT:
        raise CookieImportError("内容太长了（超过 200KB），只导出这个网站的 Cookie 就够")
    fmt = detect_format(text, platform)
    if fmt == "x_token":
        cookies = _x_token(text.strip().lower(), ct0)
    elif fmt == "json":
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise CookieImportError(f"JSON 解析不了：{exc}") from exc
        items = data.get("cookies") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise CookieImportError("JSON 里没有 Cookie 列表（要的是 [ {name, value, domain…}, … ]）")
        cookies = _from_json(items, platform)
    elif fmt == "netscape":
        cookies = _from_netscape(text)
    else:
        cookies = _from_header(text, platform)
    if ct0 and platform == "x" and fmt != "x_token" and not any(c["name"] == "ct0" for c in cookies):
        cookies += [r for r in [_cookie("ct0", ct0.strip(), ".x.com", secure=True, same_site="Lax")] if r]
    if len(cookies) > MAX_COOKIES:
        raise CookieImportError(f"Cookie 太多了（{len(cookies)} 个），只导出这个网站的就够")
    kept = [c for c in cookies if domain_ok(c["domain"], platform)]
    skipped = len(cookies) - len(kept)
    if not kept:
        raise CookieImportError(
            f"没有属于这个平台的 Cookie（要 {' / '.join(PLATFORM_DOMAINS[platform])} 的）"
            + (f"，丢掉了 {skipped} 个别的网站的" if skipped else "")
        )
    # 同名同域同路径只留最后一个。
    uniq: dict[tuple[str, str, str], dict] = {}
    for c in kept:
        uniq[(c["name"], c["domain"], c["path"])] = c
    kept = list(uniq.values())
    names = {c["name"] for c in kept}
    missing = [n for n in REQUIRED.get(platform, ()) if n not in names]
    if missing:
        raise CookieImportError(f"缺少登录必需的 Cookie：{'、'.join(missing)}（多半是没登录时导出的，或者只导出了一部分）")
    return {"state": {"cookies": kept, "origins": []}, "imported": len(kept), "skipped": skipped, "format": fmt}
