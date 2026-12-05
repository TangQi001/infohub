"""网页扫码登录：服务器上开一个无头浏览器到平台登录页，画面一秒一帧给网页看，网页上的点击、输入照着做到页面上。

为什么不只给网页一张二维码：抖音扫码确认后常常还要一步身份验证（短信验证码、点「确认」），人在网页这头，
只看二维码就过不去（2026-10-05 的教训）。整个登录页搬到网页上，要输验证码就输。

为什么无头：有界面的 Chrome 里抖音会唤起「打开 xdg-open？」这个浏览器级弹窗，挡着的时候页面收不到点击，
截图里又看不见它（2026-10-05 实测）。无头模式不弹。

状态文件（网页的 api/accounts.py 读；<名字> = <平台>_<key>_<账号 id>，见 services/accounts.login_basename）：
    <logins>/<名字>.json       {state, message, started_at, updated_at, position?}
    <logins>/<名字>.jpg        当前画面
    <logins>/<名字>.qr.jpg     只有二维码那一块（扫码优先，2026-12-05；看不见二维码时删掉）
    <logins>/<名字>.page.json  当前地址、标题
登录好了：storage_state 加密存进这个号的 session_enc，再查一次登录，结果写回 status / logged_in。
登录结束（成功、失败、超时、取消）就删掉画面和二维码截图：里面可能有手机号、头像（隐私）。

同时开的远程登录有上限（设置 login_concurrency，默认 3）：多出来的在 LoginGate 里排队，状态写 queued + 第几位。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path

from ...config import settings
from ...db import session_scope
from ...models import SocialAccount
from ...services import accounts as acc_svc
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


IMAGE_EXTS = ("jpg", "png", "qr.jpg", "page.json")


def clear_images(name: str) -> None:
    """删掉这次登录的画面、二维码、页面地址（隐私）。状态 json 留着，网页要看结果。"""
    for ext in IMAGE_EXTS:
        (LOGINS / f"{name}.{ext}").unlink(missing_ok=True)
    for tmp in (f".{name}.jpg", f".{name}.qr.jpg"):
        (LOGINS / tmp).unlink(missing_ok=True)


class LoginGate:
    """远程登录排队（2026-12-05）：同时最多 cap 个在跑，其余按先来后到等。纯逻辑，worker 每 2 秒问一次。"""

    def __init__(self) -> None:
        self.active: set[int] = set()
        self.waiting: list[int] = []

    def join(self, aid: int) -> None:
        if aid not in self.active and aid not in self.waiting:
            self.waiting.append(aid)

    def try_enter(self, aid: int, cap: int) -> int:
        """轮到了就进去，返回 0；没轮到返回排第几（从 1 数）。"""
        if aid in self.active:
            return 0
        self.join(aid)
        if len(self.active) < max(1, cap) and self.waiting[0] == aid:
            self.waiting.pop(0)
            self.active.add(aid)
            return 0
        return self.waiting.index(aid) + 1

    def leave(self, aid: int) -> None:
        self.active.discard(aid)
        if aid in self.waiting:
            self.waiting.remove(aid)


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
    def __init__(self, account_id: int, platform: str, key: str, purpose: str | None = None):
        self.account_id, self.platform, self.key, self.purpose = account_id, platform, key, purpose
        self.name = acc_svc.login_basename(account_id, platform, key)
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

    async def _visible(self, page, selectors: tuple[str, ...]):
        for sel in selectors:
            loc = page.locator(sel).first
            try:
                if await loc.count() and await loc.is_visible():
                    return loc
            except Exception:  # noqa: BLE001 -- 页面在变
                continue
        return None

    async def _shoot_qr(self, page, plat: platforms.Platform) -> bool:
        """单独截二维码那一块。要验证（验证码框、弹窗）或者看不见二维码时删掉，网页就回到完整画面。"""
        qr_file = LOGINS / f"{self.name}.qr.jpg"
        loc = None
        if plat.qr and not await self._visible(page, AIM_VERIFY):
            loc = await self._visible(page, plat.qr)
        if loc is None:
            qr_file.unlink(missing_ok=True)
            return False
        try:
            box = await loc.bounding_box()
            if not box or box["width"] < 60 or box["height"] < 60:
                qr_file.unlink(missing_ok=True)
                return False
            tmp = LOGINS / f".{self.name}.qr.jpg"
            await loc.screenshot(path=str(tmp), type="jpeg", quality=85, timeout=3000)
            tmp.replace(qr_file)
            return True
        except Exception:  # noqa: BLE001 -- 截不到就下一秒再说
            return qr_file.is_file()

    # ---------------------------------------------------------------- 主流程
    async def run(self) -> None:
        plat = platforms.for_account(self.platform, self.key, self.purpose)
        clear_images(self.name)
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
                            await self._shoot_qr(page, plat)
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
        finally:
            clear_images(self.name)  # 隐私：画面里可能有手机号、头像

    async def _finish(self, state: dict) -> None:
        set_state(self.name, state="checking", message="页面显示已经登录，正在检查…")
        clear_images(self.name)
        plat = platforms.for_account(self.platform, self.key, self.purpose)
        try:
            good, detail = await plat.check(state)
        except Exception as exc:  # noqa: BLE001 -- 检查出错也要把登录态存下来
            good, detail = None, f"检查出错：{type(exc).__name__}: {str(exc)[:200]}"
        with session_scope() as db:
            acc = db.get(SocialAccount, self.account_id)
            if acc is None:
                set_state(self.name, state="failed", message="账号在登录期间被删了")
                return
            sessions.save_state(acc, state)
            publish_global_token(db, acc, state, good)
            acc_svc.record_check(acc, good, detail)
        if good:
            set_state(self.name, state="done", message="登录成功")
        elif good is None:
            set_state(self.name, state="done", message=f"登录态已保存，但这次没查出有没有效：{detail[:200]}")
        else:
            set_state(self.name, state="failed", message=f"页面像是登录了，但检查没通过：{detail[:200]}")


def publish_global_token(db, acc: SocialAccount, state: dict | None, good: bool | None) -> bool:
    """X 采集号登录 / 检查通过：auth_token 写进全站设置，推特账号、X 搜索下一轮就用上。

    只有管理员的 X 采集号能写（2026-12-05 安全修复：以前成员登录 X 也会覆盖全站令牌）。返回写没写。"""
    if not good or not acc_svc.writes_global_credentials(db, acc):
        return False
    token = platforms.x_auth_token(state)
    if not token:
        return False
    from ...services import runtime_settings
    runtime_settings.save(db, {"x_search_auth_token": token})
    return True
