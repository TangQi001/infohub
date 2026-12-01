"""开浏览器：patchright（带反检测补丁的 Playwright）+ puppeteer-extra 的 stealth 脚本。

Chromium：镜像构建时下载到 /ms-playwright；构建时没下载成功（网络不通）的话，用宿主机只读挂到
/ms-playwright-host 的那份（patchright 1.58.2 认 chromium-1208）。pick_browsers() 在启动时二选一。
有头模式要 DISPLAY：worker 启动时在容器里起一个 Xvfb。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

STEALTH = Path(__file__).with_name("stealth.min.js")
VIEWPORT = {"width": 1440, "height": 900}
ARGS = ["--no-sandbox", "--disable-blink-features=AutomationControlled", "--disable-dev-shm-usage"]

_xvfb: subprocess.Popen | None = None
CHROMIUM = "chromium-1208"
HOST_BROWSERS = Path("/ms-playwright-host")


def pick_browsers() -> str:
    """PLAYWRIGHT_BROWSERS_PATH 里没有要的 Chromium、宿主机挂进来的有，就换成宿主机那份。"""
    cur = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or "/ms-playwright")
    if not (cur / CHROMIUM).is_dir() and (HOST_BROWSERS / CHROMIUM).is_dir():
        cur = HOST_BROWSERS
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(cur)
    return str(cur)


def ensure_display() -> str | None:
    """有头浏览器要一块屏：没有 DISPLAY 就起一个 Xvfb :99。没装 Xvfb 返回 None（只能无头）。"""
    global _xvfb
    if os.environ.get("DISPLAY"):
        return os.environ["DISPLAY"]
    if not shutil.which("Xvfb"):
        return None
    # 容器重启时 /tmp 还在：上一次留下的锁文件会让 Xvfb 以为 :99 已经有人用了、起不来
    # （2026-10-10 测试栈 docker restart 后浏览器全报「Missing X server」）。先清掉再起，起完确认它还活着。
    for stale in ("/tmp/.X99-lock", "/tmp/.X11-unix/X99"):
        try:
            os.unlink(stale)
        except OSError:
            pass
    _xvfb = subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    if _xvfb.poll() is not None:
        _xvfb = None
        return None  # 起不来就只能无头
    os.environ["DISPLAY"] = ":99"
    return ":99"


@asynccontextmanager
async def browser(*, headless: bool = True, proxy: str | None = None) -> AsyncIterator[Any]:
    from patchright.async_api import async_playwright

    if not headless and not os.environ.get("DISPLAY") and ensure_display() is None:
        headless = True  # 没屏就退回无头，总比起不来强
    async with async_playwright() as pw:
        options = {"proxy": {"server": proxy}} if proxy else {}
        b = await pw.chromium.launch(headless=headless, channel="chromium", args=ARGS, **options)
        try:
            yield b
        finally:
            await b.close()


async def new_context(b: Any, state: dict | None = None, **kw: Any) -> Any:
    ctx = await b.new_context(storage_state=state, viewport=kw.pop("viewport", VIEWPORT), locale="zh-CN", **kw)
    await ctx.add_init_script(path=str(STEALTH))
    return ctx


async def native_click(page: Any, locator: Any) -> bool:
    """真人级点击：真鼠标点中心 + 在页面里派发整套 pointer / mouse 事件。
    抖音的身份验证、封面弹窗这些组件只认整套事件，不认单纯的 click（改写自 social-auto-upload）。"""
    import asyncio

    try:
        await locator.scroll_into_view_if_needed(timeout=5000)
    except Exception:  # noqa: BLE001
        pass
    try:
        box = await locator.bounding_box()
    except Exception:  # noqa: BLE001
        box = None
    if not box:
        try:
            await locator.click(timeout=8000)
            return True
        except Exception:  # noqa: BLE001
            return False
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    try:
        await page.mouse.move(x, y)
        await asyncio.sleep(0.15)
        await page.mouse.click(x, y)
        await asyncio.sleep(0.2)
        await page.evaluate(JS_CLICK, [x, y])
        return True
    except Exception:  # noqa: BLE001
        return False


# 在页面里自己派发一整套点击事件（2026-10-05 实测：抖音登录页不认浏览器层面模拟的鼠标，页面里派发的认）。
JS_CLICK = """([x, y]) => {
  const el = document.elementFromPoint(x, y);
  if (!el) return null;
  const o = {bubbles: true, cancelable: true, composed: true, view: window, clientX: x, clientY: y, button: 0};
  const p = {...o, pointerType: 'mouse', isPrimary: true, pointerId: 1};
  el.dispatchEvent(new PointerEvent('pointerover', p));
  el.dispatchEvent(new MouseEvent('mouseover', o));
  el.dispatchEvent(new PointerEvent('pointerdown', p));
  el.dispatchEvent(new MouseEvent('mousedown', o));
  if (typeof el.focus === 'function') el.focus();
  el.dispatchEvent(new PointerEvent('pointerup', p));
  el.dispatchEvent(new MouseEvent('mouseup', o));
  el.click();
  return el.tagName;
}"""
