"""快手视频上传（cp.kuaishou.com）。页面操作改写自 social-auto-upload（MIT，见 ../NOTICE.md）。

快手的作者声明里有「内容为AI生成」类选项时一起勾上（找不到不拦：快手没有强制的 AI 声明入口）。
不支持「仅自己可见」：job.private 时直接拒发，免得测试发布误成公开。
"""
from __future__ import annotations

import asyncio

from ...browser import runtime
from .base import Steps, UploadError, UploadResult, VideoJob

UPLOAD = "https://cp.kuaishou.com/article/publish/video"
MANAGE_PATTERN = "**/article/manage/video?status=2&from=publish**"


async def _close_guides(page) -> None:
    """Joyride 引导遮罩会拦点击：点掉提示框、再把 portal 和聚光灯直接删掉。"""
    tip = page.locator('div[id^="react-joyride-step"] div[role="alertdialog"]')
    if await tip.count() and await tip.first.is_visible():
        for sel in ('[aria-label="Skip"], [data-action="skip"], button[title="Skip"]', 'button:text("跳过")',
                    'button:text("我知道了")', 'button:text("关闭")'):
            btn = page.locator('div[role="alertdialog"]').locator(sel)
            if await btn.count():
                await btn.first.click(force=True)
                await asyncio.sleep(0.5)
                break
    await page.evaluate(
        "() => { document.getElementById('react-joyride-portal')?.remove();"
        " document.querySelectorAll('.react-joyride__spotlight').forEach(e => e.remove()); }"
    )


async def _focus_desc(page) -> None:
    label = page.get_by_text("描述")
    for make in (lambda: label.locator("xpath=following-sibling::div"),
                 lambda: label.locator("xpath=following::div[@contenteditable='true'][1]"),
                 lambda: label.locator("xpath=ancestor::*[1]//div[@contenteditable='true'][1]"),
                 lambda: label.locator("xpath=following::*[@contenteditable='true'][1]")):
        try:
            loc = make().first
            await loc.wait_for(state="visible", timeout=8000)
            await loc.click(force=True)
            return
        except Exception:  # noqa: BLE001
            continue
    raise UploadError("找不到快手发布页的「描述」编辑区（可能改版了）")


async def _declare_ai(page, steps: Steps) -> None:
    for text in ("作者声明", "添加声明", "内容声明"):
        entry = page.get_by_text(text, exact=True).first
        if await entry.count():
            try:
                await entry.click(timeout=5000)
                await page.wait_for_timeout(800)
            except Exception:  # noqa: BLE001
                continue
            for opt in ("内容为AI生成", "AI生成", "该内容由AI生成", "内容由AI生成"):
                o = page.get_by_text(opt).first
                if await o.count():
                    try:
                        await o.click(timeout=5000)
                        steps(f"作者声明选了「{opt}」")
                        return
                    except Exception:  # noqa: BLE001
                        pass
            await page.keyboard.press("Escape")
    steps("没找到快手的 AI 声明选项（快手不强制），跳过")


async def _confirm_dialog(page) -> bool:
    modal = page.locator("div.ant-modal-confirm-centered:visible").first
    if not await modal.count():
        return False
    btn = modal.locator("button.ant-btn-primary:visible").first
    if await btn.count():
        await btn.click(timeout=8000)
        return True
    return False


async def upload(state: dict, job: VideoJob, *, headless: bool = False) -> UploadResult:
    steps = Steps()
    if job.private:
        return UploadResult(False, "快手发布页没有「仅自己可见」：私密测试发布只在抖音、B站做，这条不发")
    async with runtime.browser(headless=headless) as b:
        ctx = await runtime.new_context(b, state)
        page = await ctx.new_page()
        try:
            await page.goto(UPLOAD, timeout=90000)
            await page.wait_for_timeout(3000)
            if "passport.kuaishou.com" in page.url or await page.get_by_text("立即登录").count():
                raise UploadError("登录失效：快手要求重新登录，先去账号页扫码")
            btn = page.locator("button[class^='_upload-btn']")
            await btn.wait_for(state="visible", timeout=15000)
            async with page.expect_file_chooser() as fc:
                await btn.click()
            await (await fc.value).set_files(str(job.file))
            steps("视频文件已选")
            await asyncio.sleep(2)
            know = page.locator('button[type="button"] span:text("我知道了")').first
            if await know.count() and await know.is_visible():
                await know.click()
            await _close_guides(page)
            await _focus_desc(page)
            await page.keyboard.press("Control+KeyA")
            await page.keyboard.press("Delete")
            await page.keyboard.type((job.desc or job.title)[:900])
            await page.keyboard.press("Enter")
            for tag in job.tags[:3]:
                await page.keyboard.type(f"#{tag} ")
                await asyncio.sleep(1.5)
            steps(f"描述和 {len(job.tags[:3])} 个话题已填")

            async def uploaded() -> bool:
                if await page.locator("text=上传失败").count():
                    await page.locator('div.progress-div [class^="upload-btn-input"]').set_input_files(str(job.file))
                    steps("上传失败，重传一次")
                return await page.locator("text=上传中").count() == 0

            await Steps.until(uploaded, timeout=15 * 60, what="视频上传")
            steps("视频传完")
            if job.ai_declaration:
                await _close_guides(page)
                await _declare_ai(page, steps)

            async def published() -> bool:
                if not await _confirm_dialog(page):
                    pub = page.get_by_text("发布", exact=True)
                    if not await pub.count():
                        raise UploadError("找不到快手的「发布」按钮（可能改版了）")
                    await pub.click()
                await asyncio.sleep(1)
                await _confirm_dialog(page)
                try:
                    await page.wait_for_url(MANAGE_PATTERN, timeout=5000)
                    return True
                except Exception:  # noqa: BLE001
                    return False

            await Steps.until(published, timeout=120, every=1.0, what="点发布后等平台确认")
            steps("发布成功，跳到了作品管理页")
            return UploadResult(True, "已发布", url=page.url, state=await ctx.storage_state(), log=steps.lines)
        except UploadError as exc:
            return UploadResult(False, str(exc), log=steps.lines)
        except Exception as exc:  # noqa: BLE001
            return UploadResult(False, f"出错：{type(exc).__name__}: {str(exc)[:300]}", log=steps.lines)
