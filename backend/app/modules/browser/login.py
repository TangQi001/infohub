"""网页扫码登录：服务器上开一个无头浏览器到平台登录页，画面一秒一帧给网页看，网页上的点击、输入照着做到页面上。

为什么不只给网页一张二维码：抖音扫码确认后常常还要一步身份验证（短信验证码、点「确认」），人在网页这头，
只看二维码就过不去（2026-10-05 的教训）。整个登录页搬到网页上，要输验证码就输。

为什么无头：有界面的 Chrome 里抖音会唤起「打开 xdg-open？」这个浏览器级弹窗，挡着的时候页面收不到点击，
截图里又看不见它（2026-10-05 实测）。无头模式不弹。

状态文件和原来宿主机助手写的一样（网页的 api/accounts.py 照旧读）：
    <logins>/<平台>_<key>.json       {state, message, started_at, updated_at}
    <logins>/<平台>_<key>.jpg        当前画面
    <logins>/<平台>_<key>.page.json  当前地址、标题
登录好了：storage_state 加密存进这个号的 session_enc，再查一次登录，结果写回 logged_in。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from ...config import settings
from ...db import session_scope
from ...models import SocialAccount
from . import platforms, runtime, sessions

log = logging.getLogger(__name__)
LOGINS = Path(settings.data_dir) / "createhub" / "_status" / "logins"
IDLE_TIMEOUT = 300     # 秒：没人操作时最多等这么久（二维码会过期、会刷新）
ACTIVITY_GRACE = 240   # 秒：网页上每操作一次，至少再等这么久（输验证码要时间）
HARD_LIMIT = 15 * 60   # 秒：无论如何到点就收
AIM_VERIFY = ('input[placeholder*="验证码"]', 'input[placeholder*="短信"]', '[role="dialog"]', 'div[class*="verify"]')
KEYS = {"Enter", "Backspace", "Tab", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Delete"}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat()


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def set_state(name: str, **fields: object) -> None:
    LOGINS.mkdir(parents=True, exist_ok=True)
    path = LOGINS / f"{name}.json"
    try:
        cur = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cur = {}
    cur.update(fields, updated_at=_now_iso())
    _write(path, cur)


class LoginSession:
    def __init__(self, account_id: int, platform: str, key: str):
        self.account_id, self.platform, self.key = account_id, platform, key
        self.name = f"{platform}_{key}"
        self.commands: asyncio.Queue[dict] = asyncio.Queue()
        self.cancelled = False
        self.last_click: dict[str, float] = {}

    # ---------------------------------------------------------------- 网页上的操作
    async def _input_at_last_click(self, page):
        if not self.last_click:
            return None
        h = await page.evaluate_handle(
            "([x, y]) => { const e = document.elementFromPoint(x, y); "
            "return e && (e.tagName === 'INPUT' || e.tagName === 'TEXTAREA') ? e : null }",
            [self.last_click["x"], self.last_click["y"]],
        )
        return h.as_element()

    async def _apply(self, page, cmd: dict) -> None:
        kind = cmd.get("type")
        if kind == "click":
            x = min(max(float(cmd.get("x", 0)), 0.0), 1.0) * runtime.VIEWPORT["width"]
            y = min(max(float(cmd.get("y", 0)), 0.0), 1.0) * runtime.VIEWPORT["height"]
            self.last_click.update(x=x, y=y)
            await page.evaluate(runtime.JS_CLICK, [x, y])
            el = await self._input_at_last_click(page)
            if el:
                await el.focus()
        elif kind == "type":
            # 抖音登录表单不认键盘事件，但直接设值（fill）认（2026-10-05 实测）：有输入框就往里 fill。
            text = str(cmd.get("text", ""))[:64]
            el = await self._input_at_last_click(page)
            if el:
                await el.fill((await el.input_value()) + text)
            else:
                await page.keyboard.type(text, delay=60)
        elif kind == "key" and cmd.get("key") == "Backspace" and (el := await self._input_at_last_click(page)):
            await el.fill((await el.input_value())[:-1])
        elif kind == "key" and cmd.get("key") in KEYS:
            await page.keyboard.press(cmd["key"])
        elif kind == "scroll":
            clamp = lambda v: max(-3000, min(3000, int(v or 0)))  # noqa: E731
            await page.mouse.wheel(clamp(cmd.get("dx")), clamp(cmd.get("dy")))
        elif kind == "reload":
            await page.reload()

    async def _aim(self, page, plat: platforms.Platform) -> None:
        for sel in AIM_VERIFY + plat.aim:
            loc = page.locator(sel).first
            try:
                if await loc.count() and await loc.is_visible():
                    await loc.scroll_into_view_if_needed(timeout=1500)
                    return
            except Exception:  # noqa: BLE001 -- 页面在变，下一轮再对
                continue

    # ---------------------------------------------------------------- 主流程
    async def run(self) -> None:
        plat = platforms.for_account(self.platform, self.key)
        for ext in ("jpg", "png", "page.json"):
            (LOGINS / f"{self.name}.{ext}").unlink(missing_ok=True)
        if plat is None:
            set_state(self.name, state="failed", message=f"不支持的平台：{self.platform}")
            return
        set_state(self.name, state="starting", message="正在打开登录页…", started_at=_now_iso())
        frame, page_json = LOGINS / f"{self.name}.jpg", LOGINS / f"{self.name}.page.json"
        try:
            async with runtime.browser(headless=True) as b:
                ctx = await runtime.new_context(b)
                page = await ctx.new_page()
                await page.goto(plat.login_url, wait_until="commit", timeout=90000)
                started = time.monotonic()
                deadline = started + IDLE_TIMEOUT
                last_shot = last_aim = 0.0
                last_user_scroll = -1e9
                shown = False
                while True:
                    now = time.monotonic()
                    if self.cancelled:
                        set_state(self.name, state="cancelled", message="已取消")
                        return
                    if now > deadline or now - started > HARD_LIMIT:
                        set_state(self.name, state="failed", message="好几分钟没登录上（也没人操作），二维码多半过期了，点重试")
                        return
                    page = ctx.pages[-1] if ctx.pages else page  # 扫码后有的平台开新标签页：看最新的
                    while not self.commands.empty():
                        cmd = self.commands.get_nowait()
                        if cmd.get("type") == "scroll":
                            last_user_scroll = now
                        try:
                            await self._apply(page, cmd)
                        except Exception as exc:  # noqa: BLE001 -- 一次点歪了不该把整个登录弄挂
                            log.info("login %s: input %s failed: %s", self.name, cmd.get("type"), exc)
                        deadline = max(deadline, now + ACTIVITY_GRACE)
                    try:
                        done = await plat.login_done(page)
                    except Exception:  # noqa: BLE001 -- 页面跳转中查不了，下一轮再看
                        done = False
                    if done:
                        await asyncio.sleep(2)
                        state = await ctx.storage_state()
                        await self._finish(state)
                        return
                    if now - last_aim >= 2.0 and now - last_user_scroll > 8:
                        last_aim = now
                        await self._aim(page, plat)
                    if now - last_shot >= 1.0:
                        last_shot = now
                        tmp = LOGINS / f".{self.name}.jpg"
                        try:
                            await page.screenshot(path=str(tmp), type="jpeg", quality=70)
                            tmp.replace(frame)
                            _write(page_json, {"url": page.url, "title": await page.title(), "at": time.time()})
                            if not shown:
                                shown = True
                                set_state(self.name, state="waiting",
                                          message="下面就是服务器上那个浏览器的画面：用手机扫二维码；要输验证码、点按钮，就在画面上操作")
                        except Exception:  # noqa: BLE001 -- 跳转中截不到，下一秒再截
                            pass
                    await asyncio.sleep(0.4)
        except Exception as exc:  # noqa: BLE001 -- 必须写进状态文件，不然网页一直转圈
            log.exception("login %s crashed", self.name)
            set_state(self.name, state="failed", message=f"出错：{type(exc).__name__}: {str(exc)[:200]}")

    async def _finish(self, state: dict) -> None:
        set_state(self.name, state="checking", message="页面显示已经登录，正在检查…")
        plat = platforms.for_account(self.platform, self.key)
        good, detail = await plat.check(state)
        with session_scope() as db:
            acc = db.get(SocialAccount, self.account_id)
            if acc is None:
                set_state(self.name, state="failed", message="账号在登录期间被删了")
                return
            sessions.save_state(acc, state)
            if good and self.platform == "x" and (token := platforms.x_auth_token(state)):
                # X 采集号：token 直接进设置，推特账号、X 搜索下一轮就用上（不用再手动粘贴）。
                from ...services import runtime_settings
                runtime_settings.save(db, {"x_search_auth_token": token})
            acc.logged_in = good
            acc.detail = detail[:2000]
            acc.checked_at = datetime.now(timezone.utc)
        if good:
            set_state(self.name, state="done", message="登录成功")
        else:
            set_state(self.name, state="failed", message=f"页面像是登录了，但检查没通过：{detail[:200]}")
