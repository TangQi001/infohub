"""小红书视频上传（creator.xiaohongshu.com）。页面操作改写自 social-auto-upload（MIT，见 ../NOTICE.md）。

和原版的差别：内容类型声明选「AI 合成 / AI 生成」类选项（原版选的是「来源转载」，不是我们的情况）；
等上传、等发布都有时限。小红书常常每次发布都要扫码验证，遇到验证页直接停下报原因。
不支持「仅自己可见」：job.private 时直接拒发。
"""
from __future__ import annotations

import asyncio
import re

from ...browser import runtime
from .base import Steps, UploadError, UploadResult, VideoJob

XHS = "https://creator.xiaohongshu.com"
PUBLISH = f"{XHS}/publish/publish?from=homepage&target=video"
SUCCESS_PATTERN = "**/publish/success?**"

JS_CLICK_TEXT = """(t) => {
    const nodes = [...document.querySelectorAll('*')].filter(e => e.children.length === 0 && (e.textContent || '').trim() === t);
    if (!nodes.length) return false;
    let el = nodes[nodes.length - 1];
    for (let i = 0; i < 4 && el; i++) { try { el.click(); } catch (e) {} el = el.parentElement; }
    return true;
}"""


async def _fill(page, job: VideoJob, steps: Steps) -> None:
    await page.locator('input[placeholder*="填写标题"]').fill(job.title[:20])
    desc = page.locator('p[data-placeholder*="输入正文描述"]')
    await desc.click()
    await page.keyboard.press("Control+KeyA")
    await page.keyboard.press("Delete")
    if job.desc.strip():
        await page.keyboard.type(job.desc.strip()[:900])
        await page.keyboard.press("Enter")
    n = 0
    for tag in job.tags[:10]:  # 小红书话题上限 10 个，超了会卡住
        try:
            await page.keyboard.type("#" + tag, delay=30)
            box = page.locator("#creator-editor-topic-container")
            await box.wait_for(state="visible", timeout=6000)
            item = page.locator("#creator-editor-topic-container .item").first
            await item.wait_for(state="visible", timeout=4000)
            await item.click()
            n += 1
        except Exception:  # noqa: BLE001 -- 话题联想没出来：删掉打了一半的 #tag，继续
            for _ in range(len(tag) + 1):
                await page.keyboard.press("Backspace")
    steps(f"标题、正文、{n} 个话题已填")


async def _declare_ai(page, steps: Steps) -> None:
    try:
        trigger = page.get_by_text("添加内容类型声明", exact=False).first
        if not await trigger.count():
            steps("没找到「内容类型声明」入口，跳过")
            return
        await trigger.click(force=True)
        await page.wait_for_timeout(1500)
        for opt in ("笔记含AI合成内容", "包含AI生成内容", "内容由AI生成", "AI生成"):
            loc = page.locator("#publish-container div").filter(has_text=re.compile(rf"^{re.escape(opt)}$")).last
            if await loc.count():
                await loc.click(force=True)
                steps(f"内容类型声明选了「{opt}」")
                break
            if await page.evaluate(JS_CLICK_TEXT, opt):
                steps(f"内容类型声明选了「{opt}」")
                break
        else:
            await page.keyboard.press("Escape")
            steps("声明菜单里没有 AI 选项，跳过")
            return
        confirm = page.get_by_role("button", name="确认").first
        if await confirm.count():
            await confirm.click(timeout=5000)
    except Exception as exc:  # noqa: BLE001
        steps(f"AI 声明没设上（{exc}），继续")
        try:
            await page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass


async def upload(state: dict, job: VideoJob, *, headless: bool = False) -> UploadResult:
    steps = Steps()
    if job.private:
        return UploadResult(False, "小红书发布页没有「仅自己可见」：私密测试发布只在抖音、B站做，这条不发")
    async with runtime.browser(headless=headless) as b:
        ctx = await runtime.new_context(b, state, permissions=["geolocation"])
        page = await ctx.new_page()
        try:
            await page.goto(PUBLISH, timeout=90000)
            await page.wait_for_timeout(3000)
            if page.url.startswith(f"{XHS}/login"):
                raise UploadError("登录失效：小红书要求重新登录，先去账号页扫码")
            await page.locator("div[class^='upload-content'] input[class='upload-input']").set_input_files(str(job.file))
            steps("视频文件已交给上传框")

            async def uploaded() -> bool:
                title = page.locator('input[placeholder*="填写标题"]')
                if not await title.count():
                    return False
                text = await page.locator("div[class*='preview-new'], div[class*='upload']").first.inner_text()
                return any(k in text for k in ("上传成功", "重新上传", "编辑封面", "分辨率", "100%")) or await title.is_visible()

            await Steps.until(uploaded, timeout=15 * 60, what="视频上传")
            steps("视频传完")
            await _fill(page, job, steps)
            if job.ai_declaration:
                await _declare_ai(page, steps)

            async def published() -> bool:
                if "verify" in page.url or await page.get_by_text("请使用小红书App扫码").count():
                    raise UploadError("小红书要求扫码验证这次发布，自动发布做不了：在账号页重新扫码登录后再试")
                await page.locator('button:has-text("发布")').first.click()
                try:
                    await page.wait_for_url(SUCCESS_PATTERN, timeout=3000)
                    return True
                except Exception:  # noqa: BLE001
                    return False

            await Steps.until(published, timeout=120, every=1.0, what="点发布后等平台确认")
            steps("发布成功")
            return UploadResult(True, "已发布", url=page.url, state=await ctx.storage_state(), log=steps.lines)
        except UploadError as exc:
            return UploadResult(False, str(exc), log=steps.lines)
        except Exception as exc:  # noqa: BLE001
            return UploadResult(False, f"出错：{type(exc).__name__}: {str(exc)[:300]}", log=steps.lines)
        finally:
            await asyncio.sleep(0)
