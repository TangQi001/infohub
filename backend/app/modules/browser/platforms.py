"""每个平台：网页扫码从哪个页开始、怎么判断登录好了、怎么查一个登录态还有没有效。

视频平台（抖音、快手、小红书）的判断改写自 social-auto-upload（MIT，见 ../publish/NOTICE.md）；
B 站不开浏览器查，直接用 cookie 调它的 nav 接口；图文平台（知乎、CSDN）用 publish/articles 里各平台自己的检查。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx

from . import runtime

XHS = "https://creator.xiaohongshu.com"
KS_UPLOAD = "https://cp.kuaishou.com/article/publish/video"
KS_LOGIN = (
    "https://passport.kuaishou.com/pc/account/login/?sid=kuaishou.web.cp.api&callback=https%3A%2F%2Fcp.kuaishou.com"
    "%2Frest%2Finfra%2Fsts%3FfollowUrl%3Dhttps%253A%252F%252Fcp.kuaishou.com%252Farticle%252Fpublish%252Fvideo"
    "%26setRootDomain%3Dtrue"
)
DY_UPLOAD = "https://creator.douyin.com/creator-micro/content/upload"


@dataclass(frozen=True)
class Platform:
    id: str
    label: str
    media: str  # video | article
    login_url: str
    # 远程登录时页面上「登录卡」在哪：截图前先滚到它（抖音的页面比视口宽好几倍）。
    aim: tuple[str, ...]
    login_done: Callable[[Any], Awaitable[bool]]
    check: Callable[[dict | None], Awaitable[tuple[bool | None, str]]]


# ------------------------------------------------------------------ 抖音
async def _dy_done(page: Any) -> bool:
    if "creator.douyin.com/creator-micro" not in page.url:
        return False
    for marker in (page.get_by_text("扫码登录", exact=True).first, page.get_by_text("手机号登录", exact=True).first,
                   page.get_by_text("二维码失效", exact=True).first, page.get_by_role("img", name="二维码").first):
        try:
            if await marker.count() and await marker.is_visible():
                return False
        except Exception:  # noqa: BLE001
            continue
    return True


async def _dy_check(state: dict | None) -> tuple[bool | None, str]:
    if not state:
        return False, "还没有登录态"
    async with runtime.browser(headless=True) as b:
        ctx = await runtime.new_context(b, state)
        page = await ctx.new_page()
        await page.goto(DY_UPLOAD, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(2500)
        has_login = await page.get_by_text("手机号登录").count() or await page.get_by_text("扫码登录").count()
        if "content/upload" in page.url and not has_login:
            return True, "登录有效（能打开创作者中心上传页）"
        return False, "登录失效：创作者中心要求重新登录"


# ------------------------------------------------------------------ 快手
async def _ks_done(page: Any) -> bool:
    if page.url.startswith(KS_UPLOAD):
        return True
    try:
        form = page.locator("main#login-form").first
        return not await form.count() or not await form.is_visible()
    except Exception:  # noqa: BLE001
        return True


async def _ks_check(state: dict | None) -> tuple[bool | None, str]:
    if not state:
        return False, "还没有登录态"
    async with runtime.browser(headless=True) as b:
        ctx = await runtime.new_context(b, state)
        page = await ctx.new_page()
        await page.goto(KS_UPLOAD, timeout=90000)
        await page.wait_for_timeout(3000)
        if "passport.kuaishou.com" in page.url:
            return False, "登录失效：跳到了登录页"
        if await page.get_by_text("立即登录").count():
            return False, "登录失效：停在介绍页"
        try:
            await page.locator("button[class^='_upload-btn']").wait_for(state="visible", timeout=10000)
            return True, "登录有效（能看到上传按钮）"
        except Exception:  # noqa: BLE001
            return False, "没看到上传按钮，按失效处理"


# ------------------------------------------------------------------ 小红书
async def _xhs_done(page: Any) -> bool:
    if page.url.startswith(f"{XHS}/login"):
        return False
    box = page.locator("div[class*='login-box']").first
    try:
        return not await box.count() or not await box.is_visible()
    except Exception:  # noqa: BLE001
        return True


async def _xhs_check(state: dict | None) -> tuple[bool | None, str]:
    if not state:
        return False, "还没有登录态"
    async with runtime.browser(headless=True) as b:
        ctx = await runtime.new_context(b, state)
        page = await ctx.new_page()
        await page.goto(f"{XHS}/publish/publish?from=homepage&target=video", timeout=90000)
        await page.wait_for_timeout(3000)
        if page.url.startswith(f"{XHS}/login"):
            return False, "登录失效：跳到了登录页"
        box = page.locator("div[class*='login-box']").first
        if await box.count() and await box.is_visible():
            return False, "登录失效：停在扫码页"
        return True, "登录有效（能打开创作者中心发布页）"


# ------------------------------------------------------------------ B 站
def bili_cookies(state: dict | None) -> dict[str, str]:
    """两种格式都认：Playwright storage_state（网页扫码登录来的）、biliup 的 cookie_info（老 sau 导进来的）。"""
    if not state:
        return {}
    if isinstance(state.get("cookie_info"), dict):
        return {c["name"]: c["value"] for c in state["cookie_info"].get("cookies") or [] if c.get("name")}
    return {c["name"]: c["value"] for c in state.get("cookies") or []
            if c.get("name") and "bilibili.com" in (c.get("domain") or "")}


async def _bili_done(page: Any) -> bool:
    names = {c.get("name") for c in await page.context.cookies() if "bilibili.com" in (c.get("domain") or "")}
    return "SESSDATA" in names and "bili_jct" in names


async def _bili_check(state: dict | None) -> tuple[bool | None, str]:
    ck = bili_cookies(state)
    if not ck.get("SESSDATA"):
        return False, "还没有登录态"
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com"}) as c:
        r = await c.get("https://api.bilibili.com/x/web-interface/nav", cookies=ck)
    data = r.json().get("data") or {}
    if data.get("isLogin"):
        return True, f"登录有效（{data.get('uname') or data.get('mid')}）"
    return False, "登录失效：B 站说没登录"


# ------------------------------------------------------------------ X（采集号，2026-12-03）
# 只为拿 auth_token：推特账号、X 搜索的采集都靠它（collectors/xweb.py 用它换 ct0）。
# 登录好没有就看 x.com 的 auth_token cookie；检查也只看它在不在——真失效时采集那边会报「换不到 ct0」。
def x_auth_token(state: dict | None) -> str:
    for c in (state or {}).get("cookies") or []:
        if c.get("name") == "auth_token" and (c.get("domain") or "").lstrip(".").endswith(("x.com", "twitter.com")):
            return str(c.get("value") or "")
    return ""


async def _x_done(page: Any) -> bool:
    return bool(x_auth_token({"cookies": await page.context.cookies()}))


async def _x_check(state: dict | None) -> tuple[bool | None, str]:
    if not x_auth_token(state):
        return False, "还没有登录态（没有 auth_token）"
    return True, "登录有效（拿到了 auth_token，推特账号和 X 搜索会用它）"


# ------------------------------------------------------------------ 图文平台
def _article(pid: str) -> tuple[str, Callable, Callable]:
    from ..publish.articles import PLATFORMS as ARTICLES
    from ..publish.articles.common import PublishError, Session

    mod = ARTICLES[pid]
    last = [0.0]

    async def done(page: Any) -> bool:
        # 每 3 秒才真调一次接口：主循环 0.4 秒一轮，没必要把平台的接口刷得那么勤。
        if time.monotonic() - last[0] < 3:
            return False
        last[0] = time.monotonic()
        return await mod.login_done(page.context)

    async def check(state: dict | None) -> tuple[bool | None, str]:
        try:
            async with Session(pid, "check", state) as s:
                r = await mod.check(s)
            return bool(r.get("ok")), str(r.get("detail") or "")
        except PublishError as exc:
            return False, str(exc)

    return mod.LOGIN_URL, done, check


def _build() -> dict[str, Platform]:
    zh_url, zh_done, zh_check = _article("zhihu")
    cs_url, cs_done, cs_check = _article("csdn")
    return {p.id: p for p in (
        Platform("douyin", "抖音", "video", "https://creator.douyin.com/",
                 ('div#animate_qrcode_container', 'div[class*="animate_qrcode_container"]',
                  'div[class*="scan_qrcode_login_content"]', 'img[aria-label="二维码"]'), _dy_done, _dy_check),
        Platform("kuaishou", "快手", "video", KS_LOGIN, ('div.qr-login', 'img[alt="qrcode"]'), _ks_done, _ks_check),
        Platform("xiaohongshu", "小红书", "video", f"{XHS}/login", ('.login-box-container',), _xhs_done, _xhs_check),
        Platform("bilibili", "B站", "video", "https://passport.bilibili.com/login",
                 ('div.login-scan-box', 'div[class*="qrcode"]', 'canvas'), _bili_done, _bili_check),
        Platform("zhihu", "知乎", "article", zh_url, (), zh_done, zh_check),
        Platform("csdn", "CSDN", "article", cs_url, ('div.login-box',), cs_done, cs_check),
        Platform("x", "X", "collect", "https://x.com/i/flow/login",
                 ('input[autocomplete="username"]', 'input[name="password"]', 'input[name="text"]'), _x_done, _x_check),
    )}


_PLATFORMS: dict[str, Platform] | None = None


def get(pid: str) -> Platform | None:
    global _PLATFORMS
    if _PLATFORMS is None:
        _PLATFORMS = _build()
    return _PLATFORMS.get(pid)


# ------------------------------------------------------------------ 搜索号（2026-10-10）
# 标识（key）叫 radar 的号是「搜索号」：需求雷达拿它去平台网页版搜（modules/browser/search.py），
# 登录的是 www 站而不是创作者中心——抖音、快手的创作者登录态在 www 上搜不了。
# 判断登录好没有、查登录都看 www 站本身：搜索页上还弹不弹「登录后即可搜索」。
SEARCH_KEY = "radar"
_SEARCH_SITES = {
    # 平台: (登录从哪开始, 没登录时搜索页上会出现的字)
    "douyin": ("https://www.douyin.com/search/AI?type=video", ("登录后即可搜索", "扫码登录")),
    "kuaishou": ("https://www.kuaishou.com/search/video?searchKey=AI", ("立即登录",)),
    "xiaohongshu": ("https://www.xiaohongshu.com/explore", ("手机号登录", "扫码登录", "登录后推荐更懂你的笔记")),
}
_SESSION_COOKIE = {"douyin": ("sessionid",), "kuaishou": ("kuaishou.server.webday7_st", "kuaishou.server.web_st", "userId")}


async def _visible_any(page: Any, words: tuple[str, ...]) -> bool:
    for w in words:
        loc = page.get_by_text(w).first
        try:
            if await loc.count() and await loc.is_visible():
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _search_variant(base: Platform) -> Platform:
    url, words = _SEARCH_SITES[base.id]

    async def done(page: Any) -> bool:
        names = {c.get("name") for c in await page.context.cookies()}
        if base.id in _SESSION_COOKIE and not names & set(_SESSION_COOKIE[base.id]):
            return False
        return not await _visible_any(page, words)

    async def check(state: dict | None) -> tuple[bool | None, str]:
        if not state:
            return False, "还没有登录态"
        async with runtime.browser(headless=True) as b:
            ctx = await runtime.new_context(b, state)
            page = await ctx.new_page()
            await page.goto(url, wait_until="commit", timeout=60000)
            await page.wait_for_timeout(8000)
            if await _visible_any(page, words):
                return False, f"登录失效：{base.label}网页版要求登录"
            return True, f"登录有效（{base.label}网页版能搜）"

    return Platform(base.id, base.label, base.media, url, base.aim, done, check)


def for_account(pid: str, key: str) -> Platform | None:
    """这个号用哪套登录 / 检查：搜索号（radar）走 www 站，其余走创作者中心。"""
    base = get(pid)
    if base is not None and key == SEARCH_KEY and pid in _SEARCH_SITES:
        return _search_variant(base)
    return base
