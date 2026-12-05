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
    # 扫码优先（2026-12-05）：二维码在哪个元素里，远程登录时单独截这一块给弹窗显示大图。空 = 这个平台不扫码（X）。
    qr: tuple[str, ...] = ()
    # 仅登录：能登录、能检查，还没有上传自动化（微博、视频号）。
    login_only: bool = False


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


# 已登录的 x.com/home 上一定有的元素；没登录会被送到 /i/flow/login 或 /login。
X_LOGGED_IN = ('[data-testid="SideNav_AccountSwitcher_Button"]', '[data-testid="AppTabBar_Home_Link"]',
               '[data-testid="primaryColumn"]')
X_LOGIN_PATHS = ("/i/flow/login", "/login", "/i/flow/signup", "/account/access")
_HEAVY = {"image", "media", "font"}


async def _skip_heavy(route: Any) -> None:
    """检查只要看页面结构：图片、视频、字体一概不下，省流量也快。"""
    if route.request.resource_type in _HEAVY:
        await route.abort()
    else:
        await route.continue_()


def x_verdict(url: str, marker_seen: bool) -> tuple[bool | None, str]:
    """打开 x.com/home 之后怎么判（纯函数，测试用）。"""
    path = "/" + url.split("://", 1)[-1].partition("/")[2]
    if any(path.startswith(p) for p in X_LOGIN_PATHS):
        if path.startswith("/account/access"):
            return False, "登录失效：X 要求验证这个账号（被锁或要人机验证）"
        return False, "登录失效：X 把首页跳到了登录页"
    if marker_seen:
        return True, "登录有效（能打开 X 首页）"
    return None, f"没查出来：首页没加载出登录后的元素（停在 {url[:120]}）"


async def _x_check(state: dict | None) -> tuple[bool | None, str]:
    """真打开一次 x.com/home 看是不是登录状态（2026-12-05；以前只看 auth_token 在不在）。
    图片、视频、字体都不加载，看到登录后的元素就收。"""
    if not x_auth_token(state):
        return False, "还没有登录态（没有 auth_token）"
    async with runtime.browser(headless=True) as b:
        ctx = await runtime.new_context(b, state)
        await ctx.route("**/*", _skip_heavy)
        page = await ctx.new_page()
        await page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=60000)
        seen = False
        try:
            await page.locator(", ".join(X_LOGGED_IN)).first.wait_for(state="attached", timeout=20000)
            seen = True
        except Exception:  # noqa: BLE001 - 没等到就按 URL 判
            pass
        return x_verdict(page.url, seen)


# ------------------------------------------------------------------ 微博（仅登录，2026-12-05）
WEIBO_LOGIN = "https://passport.weibo.com/sso/signin?entry=miniblog&source=miniblog&url=https%3A%2F%2Fweibo.com%2F"


def _cookies_of(state: dict | None, *domains: str) -> dict[str, str]:
    return {c["name"]: c.get("value", "") for c in (state or {}).get("cookies") or []
            if c.get("name") and (c.get("domain") or "").lstrip(".").endswith(domains)}


async def _weibo_done(page: Any) -> bool:
    if "passport.weibo.com" in page.url or "weibo.com" not in page.url:
        return False
    names = _cookies_of({"cookies": await page.context.cookies()}, "weibo.com")
    return bool(names.get("SUB")) and ("ALF" in names or "SCF" in names or "SSOLoginState" in names)


def weibo_verdict(data: Any) -> tuple[bool | None, str]:
    """weibo.com/ajax 接口的回包怎么判：ok=1 登录着，ok=-100 要登录。"""
    if isinstance(data, dict) and data.get("ok") == 1:
        return True, "登录有效（微博接口认这个登录）"
    if isinstance(data, dict) and data.get("ok") == -100:
        return False, "登录失效：微博说要重新登录"
    return None, "没查出来：微博接口回了看不懂的内容"


async def _weibo_check(state: dict | None) -> tuple[bool | None, str]:
    ck = _cookies_of(state, "weibo.com")
    if not ck.get("SUB"):
        return False, "还没有登录态（没有 SUB）"
    async with httpx.AsyncClient(timeout=20, follow_redirects=False, headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://weibo.com/", "X-Requested-With": "XMLHttpRequest",
    }) as c:
        r = await c.get("https://weibo.com/ajax/feed/allGroups", cookies=ck)
    if r.status_code in (301, 302):
        return False, "登录失效：微博把请求跳到了登录页"
    try:
        return weibo_verdict(r.json())
    except ValueError:
        return None, f"没查出来：微博接口返回 HTTP {r.status_code}"


# ------------------------------------------------------------------ 视频号（仅登录，2026-12-05）
CHANNELS = "https://channels.weixin.qq.com"


async def _channels_done(page: Any) -> bool:
    return page.url.startswith(f"{CHANNELS}/platform") and "login" not in page.url


async def _channels_check(state: dict | None) -> tuple[bool | None, str]:
    if not state:
        return False, "还没有登录态"
    async with runtime.browser(headless=True) as b:
        ctx = await runtime.new_context(b, state)
        await ctx.route("**/*", _skip_heavy)
        page = await ctx.new_page()
        await page.goto(f"{CHANNELS}/platform", wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(4000)
        if "login" in page.url:
            return False, "登录失效：视频号助手跳到了登录页"
        return True, "登录有效（能打开视频号助手）"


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
    dy_aim = ('div#animate_qrcode_container', 'div[class*="animate_qrcode_container"]',
              'div[class*="scan_qrcode_login_content"]', 'img[aria-label="二维码"]')
    ks_aim = ('div.qr-login', 'img[alt="qrcode"]')
    bili_aim = ('div.login-scan-box', 'div[class*="qrcode"]', 'canvas')
    wb_aim = ('div[class*="qrcode"]', 'img[src*="qr"]', 'canvas')
    ch_aim = ('div.qrcode-wrap', 'div[class*="qrcode"]', 'iframe', 'img[class*="qrcode"]')
    return {p.id: p for p in (
        Platform("douyin", "抖音", "video", "https://creator.douyin.com/", dy_aim, _dy_done, _dy_check, qr=dy_aim),
        Platform("kuaishou", "快手", "video", KS_LOGIN, ks_aim, _ks_done, _ks_check, qr=ks_aim),
        Platform("xiaohongshu", "小红书", "video", f"{XHS}/login", ('.login-box-container',), _xhs_done, _xhs_check,
                 qr=('img[class*="qrcode"]', 'div[class*="qrcode"]', '.login-box-container')),
        Platform("bilibili", "B站", "video", "https://passport.bilibili.com/login", bili_aim, _bili_done, _bili_check,
                 qr=bili_aim),
        Platform("zhihu", "知乎", "article", zh_url, (), zh_done, zh_check,
                 qr=('div[class*="Qrcode"]', 'img[class*="Qrcode"]', 'canvas')),
        Platform("csdn", "CSDN", "article", cs_url, ('div.login-box',), cs_done, cs_check,
                 qr=('div[class*="qrcode"]', 'img[class*="qrcode"]', 'div.login-box')),
        Platform("x", "X", "collect", "https://x.com/i/flow/login",
                 ('input[autocomplete="username"]', 'input[name="password"]', 'input[name="text"]'), _x_done, _x_check),
        Platform("weibo", "微博", "login", WEIBO_LOGIN, wb_aim, _weibo_done, _weibo_check, qr=wb_aim, login_only=True),
        Platform("channels", "视频号", "login", f"{CHANNELS}/login.html", ch_aim, _channels_done, _channels_check,
                 qr=ch_aim, login_only=True),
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

    return Platform(base.id, base.label, base.media, url, base.aim, done, check, qr=base.qr)


def for_account(pid: str, key: str, purpose: str | None = None) -> Platform | None:
    """这个号用哪套登录 / 检查：采集号（purpose=collect，老的按标识 radar 认）走 www 站，其余走创作者中心。"""
    base = get(pid)
    if base is not None and (purpose == "collect" or key == SEARCH_KEY) and pid in _SEARCH_SITES:
        return _search_variant(base)
    return base
