"""视频上传器的共用接口：每个平台一个 `async def upload(state, job, *, headless) -> UploadResult`。

上传器只管「拿着这份登录态，把这条片子发到这个平台」：开浏览器、传文件、填标题话题、勾 AI 声明、点发布、
等到平台确认。排队、节奏、选号、写结果是 ../queue.py 的事。每一步都有时限：平台改版时宁可报错，也不能卡死队列。
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path


class UploadError(RuntimeError):
    """可以直接念给人听的失败原因。"""


@dataclass
class VideoJob:
    file: Path
    title: str
    desc: str = ""
    tags: list[str] = field(default_factory=list)
    cover: Path | None = None
    # 仅自己可见（抖音、B站支持；第一条测试发布用它，别的平台忽略）。
    private: bool = False
    # 声明「内容由 AI 生成」：CreateHub 的片子都是 AI 配音 / AI 写稿，平台规范要求如实声明。
    ai_declaration: bool = True


@dataclass
class UploadResult:
    ok: bool
    detail: str
    url: str = ""
    # 发布过程中平台刷新过 cookie：交回去存进保险箱，下次接着用。
    state: dict | None = None
    log: list[str] = field(default_factory=list)


class Steps:
    """记一路做了什么（失败时看得出卡在哪一步），并给「一直等」的循环兜时限。"""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.t0 = time.monotonic()

    def __call__(self, text: str) -> None:
        self.lines.append(f"{int(time.monotonic() - self.t0):>4}s {text}")

    @staticmethod
    async def until(check, *, timeout: float, every: float = 2.0, what: str = "") -> None:
        """每 every 秒问一次 check()，真了就返回；到时限还没真，抛 UploadError。"""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                if await check():
                    return
            except UploadError:
                raise  # check 自己判定「不能再等了」（比如要短信验证）：立刻停
            except Exception:  # noqa: BLE001 -- 页面在变，下一轮再问
                pass
            await asyncio.sleep(every)
        raise UploadError(f"{what or '等待'}超过 {int(timeout)} 秒")
