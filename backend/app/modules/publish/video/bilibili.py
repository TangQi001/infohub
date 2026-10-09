"""B 站视频上传：调 biliup（biliup-rs，MIT）的命令行。

登录态两种来源都认（../browser/platforms.bili_cookies）：网页扫码登录来的 storage_state（只有 web cookie，
用 `--submit web` 提交），老 sau 导进来的 biliup 格式（带 app token，用 `--submit app`）。
biliup 要一个 cookie 文件：临时写一份、用完就删，登录态本身只在保险箱里。

AI 声明：biliup 没有对应的提交字段，就在简介末尾写明「本视频含 AI 生成内容」。仅自己可见用 `--is-only-self 1`。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from ...browser.platforms import bili_cookies
from .base import Steps, UploadResult, VideoJob

BILIUP = os.environ.get("BILIUP_BIN") or shutil.which("biliup") or "/usr/local/bin/biliup"
AI_NOTE = "（本视频含 AI 生成内容）"


def _cookie_file(state: dict, path: Path) -> str:
    """biliup 的 cookie 文件格式；返回该用哪个提交接口。"""
    if isinstance(state.get("cookie_info"), dict):
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        return "app" if (state.get("token_info") or {}).get("access_token") else "web"
    ck = bili_cookies(state)
    path.write_text(json.dumps({
        "cookie_info": {"cookies": [{"name": k, "value": v} for k, v in ck.items()], "domains": [".bilibili.com"]},
        "sso": [], "token_info": {}, "platform": "web",
    }, ensure_ascii=False), encoding="utf-8")
    return "web"


async def upload(state: dict, job: VideoJob, *, headless: bool = False, tid: int = 230, line: str = "bda2") -> UploadResult:
    steps = Steps()
    if not Path(BILIUP).exists():
        return UploadResult(False, f"browser 容器里没有 biliup（{BILIUP}）")
    if not bili_cookies(state).get("SESSDATA"):
        return UploadResult(False, "B 站登录态里没有 SESSDATA：先在账号页扫码登录")
    tmp = Path(tempfile.mkdtemp(prefix="bili-"))
    try:
        cookie = tmp / "cookies.json"
        submit = _cookie_file(state, cookie)
        desc = (job.desc or job.title).strip()
        if job.ai_declaration and AI_NOTE not in desc:
            desc = f"{desc}\n{AI_NOTE}"
        args = [BILIUP, "-u", str(cookie), "upload", "--submit", submit, "--tid", str(tid),
                "--title", job.title[:80], "--desc", desc[:2000], "--tag", ",".join(t[:20] for t in job.tags[:10]) or "AI",
                "--copyright", "1"]
        # 上传线路写死一条：不写时 biliup 测速挑线，2026-10-10 挑中的 bldsa（upos-cs-upcdnbldsa）证书 7 月就过期了，
        # 直接 TLS 失败。设置里能换（publish_bilibili_line），留空 = 让 biliup 自己挑。
        if line:
            args += ["--line", line]
        if job.private:
            args += ["--is-only-self", "1"]
        if job.cover:
            args += ["--cover", str(job.cover)]
        args.append(str(job.file))
        steps(f"biliup 上传（{submit} 接口{'，仅自己可见' if job.private else ''}）")
        proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                    cwd=str(tmp))
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=30 * 60)
        except asyncio.TimeoutError:
            proc.kill()
            return UploadResult(False, "biliup 跑了 30 分钟没结束，已中止", log=steps.lines)
        text = out.decode("utf-8", errors="replace")
        tail = " ".join(text.strip().splitlines()[-3:])[-400:]
        bv = re.search(r"BV[0-9A-Za-z]{10}", text)
        if proc.returncode == 0 and (bv or re.search(r"投稿成功|success", text, re.I)):
            steps("投稿成功")
            # biliup 可能刷新了 cookie：把它写回去（只在原来就是 biliup 格式时）。
            new_state = None
            if isinstance(state.get("cookie_info"), dict):
                try:
                    new_state = json.loads(cookie.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    new_state = None
            return UploadResult(True, "已投稿" + ("（仅自己可见）" if job.private else ""),
                                url=f"https://www.bilibili.com/video/{bv.group(0)}" if bv else "", state=new_state, log=steps.lines)
        return UploadResult(False, f"biliup 失败（退出码 {proc.returncode}）：{tail}", log=steps.lines)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
