"""抖音视频上传（creator.douyin.com）。页面操作改写自 social-auto-upload（MIT，见 ../NOTICE.md）。

和原版的差别：
- 每个「一直等」都有时限（原版几处 while True，平台改版时会把队列卡死）；
- 「仅自己可见」：job.private 时一定要设上，设不上就**不发**（第一条测试发布靠它，绝不能误发成公开）；
- 不碰「同步到今日头条 / 西瓜」开关（原版会把它打开）；
- 要短信验证时直接停下报原因（没有人在旁边输验证码）。
"""
from __future__ import annotations

import asyncio

from ...browser import runtime
from .base import Steps, UploadError, UploadResult, VideoJob

UPLOAD = "https://creator.douyin.com/creator-micro/content/upload"
MANAGE = "https://creator.douyin.com/creator-micro/content/manage"


async def _clear_overlays(page) -> None:
    """填完话题后残留的提及下拉、新手引导浮层会拦截点击：清掉（保留模态框，比如声明弹窗）。"""
    try:
        await page.keyboard.press("Escape")
    except Exception:  # noqa: BLE001
        pass
    try:
        await page.evaluate(
            """() => {
                if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
                document.querySelectorAll('.shepherd-element,.shepherd-modal-overlay-container').forEach(e=>e.remove());
                document.querySelectorAll('[class*="mention-wrapper"]').forEach(e=>{ const p=e.closest('.semi-portal'); (p||e).remove(); });
                document.querySelectorAll('.semi-portal').forEach(e=>{ if(!e.querySelector('.semi-modal, .semi-modal-content')) e.remove(); });
            }"""
        )
    except Exception:  # noqa: BLE001
        pass
    await page.wait_for_timeout(400)


async def _declare_ai(page, steps: Steps) -> None:
    """「自主声明」→「内容由AI生成」→ 确定。设不上就不发（平台规范要求如实声明）。"""
    await _clear_overlays(page)
    for text in ("请选择自主声明", "请选择声明类型", "添加自主声明", "自主声明", "作品声明"):
        entry = page.get_by_text(text).first
        if await entry.count():
            try:
                await entry.click(timeout=6000)
            except Exception:  # noqa: BLE001
                await runtime.native_click(page, entry)
            await page.wait_for_timeout(1200)
            break
    dialog = page.locator(".semi-modal-content").filter(has_text="请选择声明类型").first
    if not await dialog.count():
        dialog = page.locator(".semi-modal-body").filter(has_text="请选择声明类型").first
    if not await dialog.count():
        raise UploadError("「自主声明」弹窗没打开，没法声明 AI 生成，这条不发")
    option = dialog.locator("label.semi-radio").filter(has_text="内容由AI生成").first
    if await option.count():
        try:
            await option.click(timeout=6000)
        except Exception:  # noqa: BLE001
            await runtime.native_click(page, option)
    else:
        await dialog.get_by_text("内容由AI生成", exact=True).first.click(timeout=6000, force=True)
    await page.wait_for_timeout(400)
    confirm = dialog.locator("button.semi-button-primary").filter(has_text="确定").first
    if not await confirm.count():
        confirm = page.get_by_role("button", name="确定").first
    try:
        await confirm.click(timeout=6000)
    except Exception:  # noqa: BLE001
        await runtime.native_click(page, confirm)
    try:
        await dialog.wait_for(state="hidden", timeout=6000)
    except Exception:  # noqa: BLE001
        pass
    steps("已声明「内容由AI生成」")


async def _set_private(page, steps: Steps) -> None:
    """「谁可以看」→「仅自己可见」。设不上就抛错：要私密发布的时候宁可不发。"""
    await _clear_overlays(page)
    label = page.locator("label").filter(has_text="仅自己可见").first
    if not await label.count():
        label = page.get_by_text("仅自己可见", exact=True).first
    if not await label.count():
        raise UploadError("找不到「仅自己可见」选项（发布页可能改版了），按要求私密发布，所以这条不发")
    try:
        await label.click(timeout=6000)
    except Exception:  # noqa: BLE001
        await runtime.native_click(page, label)
    await page.wait_for_timeout(600)
    checked = await page.evaluate(
        """() => [...document.querySelectorAll('label')].some(l => (l.textContent||'').includes('仅自己可见')
              && (l.className.includes('checked') || (l.querySelector('input') && l.querySelector('input').checked)))"""
    )
    if not checked:
        raise UploadError("点了「仅自己可见」但没选上，按要求私密发布，所以这条不发")
    steps("已设为仅自己可见")


async def _auto_cover(page) -> None:
    if await page.get_by_text("请设置封面后再发布").first.is_visible():
        rec = page.locator('[class^="recommendCover-"]').first
        if await rec.count():
            await rec.click()
            await asyncio.sleep(1)
            if await page.get_by_text("是否确认应用此封面？").first.is_visible():
                await page.get_by_role("button", name="确定").click()
                await asyncio.sleep(1)


async def upload(state: dict, job: VideoJob, *, headless: bool = False) -> UploadResult:
    steps = Steps()
    async with runtime.browser(headless=headless) as b:
        ctx = await runtime.new_context(b, state, permissions=["geolocation"])
        page = await ctx.new_page()
        try:
            await page.goto(UPLOAD, wait_until="domcontentloaded", timeout=90000)
            await page.wait_for_timeout(2000)
            if "content/upload" not in page.url or await page.get_by_text("扫码登录").count():
                raise UploadError("登录失效：创作者中心要求重新登录，先去账号页扫码")
            inp = page.locator("input.upload-btn-input, div[class^='container'] input[accept]").first
            if not await inp.count():
                inp = page.locator("div[class^='container'] input[type='file']").first
            await inp.wait_for(state="attached", timeout=60000)
            await inp.set_input_files(str(job.file))
            steps("视频文件已交给上传框")

            await Steps.until(lambda: _on_publish_page(page), timeout=180, every=1.5, what="进入发布页")
            steps("进入发布页")

            title = page.locator('input[placeholder*="填写作品标题"]').first
            await title.wait_for(state="visible", timeout=120000)
            await title.fill(job.title[:30])
            editor = page.locator('div.zone-container[contenteditable="true"]').first
            await editor.wait_for(state="visible", timeout=120000)
            await editor.click()
            await page.keyboard.press("Control+KeyA")
            await page.keyboard.press("Delete")
            if job.desc.strip():
                await page.keyboard.type(job.desc.strip()[:900])
            for tag in job.tags[:5]:
                await page.keyboard.type(" #" + tag)
                await page.keyboard.press("Space")
            await page.keyboard.press("Escape")
            steps(f"标题、简介、{len(job.tags[:5])} 个话题已填")

            async def uploaded() -> bool:
                if await page.locator('div.progress-div > div:has-text("上传失败")').count():
                    await page.locator('div.progress-div [class^="upload-btn-input"]').set_input_files(str(job.file))
                    steps("上传失败，重传一次")
                return await page.locator('[class^="long-card"] div:has-text("重新上传")').count() > 0

            await Steps.until(uploaded, timeout=15 * 60, what="视频上传")
            steps("视频传完")

            if job.ai_declaration:
                await _declare_ai(page, steps)
            if job.private:
                await _set_private(page, steps)

            async def published() -> bool:
                await page.evaluate(
                    "() => { document.querySelectorAll('.shepherd-element, .shepherd-modal-overlay-container, [class*=\"mention-wrapper\"]').forEach(e => e.remove()); }"
                )
                sms = page.locator('input[placeholder*="验证码"], input[placeholder*="短信"]').first
                if await sms.count() and await sms.is_visible():
                    raise UploadError("抖音要求短信验证（身份验证），自动发布没法输验证码：先在账号页重新扫码登录一次")
                btn = page.get_by_role("button", name="发布", exact=True)
                if await btn.count():
                    await btn.click(force=True)
                try:
                    await page.wait_for_url(f"{MANAGE}**", timeout=3000)
                    return True
                except Exception:  # noqa: BLE001
                    await _auto_cover(page)
                    return False

            try:
                await Steps.until(published, timeout=180, every=1.0, what="点发布后等平台确认")
            except UploadError:
                raise
            steps("发布成功，跳到了作品管理页")
            return UploadResult(True, "已发布" + ("（仅自己可见）" if job.private else ""), url=page.url,
                                state=await ctx.storage_state(), log=steps.lines)
        except UploadError as exc:
            return UploadResult(False, str(exc), state=None, log=steps.lines)
        except Exception as exc:  # noqa: BLE001
            return UploadResult(False, f"出错：{type(exc).__name__}: {str(exc)[:300]}", log=steps.lines)


async def _on_publish_page(page) -> bool:
    return "content/publish" in page.url or "content/post/video" in page.url
