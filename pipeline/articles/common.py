"""图文发布的公共部分（2026-10-09）：登录态、HTTP 会话、Markdown 转换、图片搬运。

和 social-auto-upload 的分工：登录态（Playwright storage_state）还是存在
`<sau>/cookies/<平台>_<账号>.json`，网页扫码登录（ops/remote_login.py）存的就是它；
但**发文章不走 sau**——sau 只有视频/图文笔记的上传器。这里每个平台一个文件，
用 Playwright 的 APIRequestContext 带着 cookie 直接调平台自己编辑器用的接口
（不开浏览器，几秒钟一篇）。接口形状参考了开源项目 Wechatsync（wechatsync/Wechatsync，GPL-3.0）
和 zhihu_obsidian 的公开源码——只借「调哪个接口、带什么字段」这些事实，代码是重写的，不是复制。

跑在 sau 的 venv 里（它装了 playwright）：`<sau>/.venv/bin/python article_cli.py …`。
`markdown` 包是额外装进去的：`uv pip install --python <sau>/.venv/bin/python markdown`。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

SAU = Path(os.environ.get("TUOKEN_SAU", str(Path.home() / "tools/social-auto-upload")))
COOKIES = SAU / "cookies"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
KEY_RE = re.compile(r"[a-z0-9_-]{1,32}")
IMG_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}
IMG_RE = re.compile(r"!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")


class PublishError(Exception):
    """可以直接念给人听的失败原因。"""


def cookie_file(platform: str, key: str) -> Path:
    if not KEY_RE.fullmatch(key):
        raise PublishError(f"账号标识不合法：{key}")
    return COOKIES / f"{platform}_{key}.json"


@dataclass
class Article:
    title: str
    markdown: str
    tags: list[str] = field(default_factory=list)
    summary: str = ""
    cover: str = ""               # 本地路径或 URL，可空
    assets_dir: Path | None = None  # Markdown 里相对路径的图片从这里找
    original: bool = True         # 原创声明（知乎 / CSDN 都有）
    ai_generated: bool = False    # 有 AI 参与：知乎发布时勾「包含 AI 辅助创作」
    warnings: list[str] = field(default_factory=list)


@dataclass
class Resp:
    status: int
    text: str
    headers: dict[str, str]

    def json(self) -> Any:
        try:
            return json.loads(self.text)
        except ValueError:
            raise PublishError(f"接口返回的不是 JSON（HTTP {self.status}）：{self.text[:200]}") from None


class Session:
    """带登录态的 HTTP 会话。不开浏览器，只加载 storage_state 里的 cookie。"""

    def __init__(self, platform: str, key: str):
        self.platform, self.key = platform, key
        self.file = cookie_file(platform, key)
        self._pw = None
        self.req = None
        self.state: dict = {}

    async def __aenter__(self) -> "Session":
        from playwright.async_api import async_playwright

        if not self.file.is_file():
            raise PublishError(f"还没有登录文件 {self.file.name}：先在账号页扫码登录")
        self.state = json.loads(self.file.read_text(encoding="utf-8"))
        self._pw = await async_playwright().start()
        self.req = await self._pw.request.new_context(
            storage_state=str(self.file), user_agent=UA,
            extra_http_headers={"Accept-Language": "zh-CN,zh;q=0.9"},
        )
        return self

    async def __aexit__(self, *exc) -> None:
        if self.req:
            await self.req.dispose()
        if self._pw:
            await self._pw.stop()

    def cookie(self, name: str, domain: str = "") -> str:
        for c in self.state.get("cookies", []):
            if c.get("name") == name and domain in (c.get("domain") or ""):
                return c.get("value") or ""
        return ""

    async def call(
        self, method: str, url: str, *, headers: dict | None = None, json_body: Any = None,
        form: dict | None = None, multipart: dict | None = None, data: bytes | str | None = None,
        timeout: float = 60.0,
    ) -> Resp:
        kw: dict[str, Any] = {}
        hdr = dict(headers or {})
        if json_body is not None:
            kw["data"] = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            # 头名大小写不敏感：调用方（比如 CSDN 的签名头）可能已经带了小写的 content-type，别再塞一个。
            if not any(k.lower() == "content-type" for k in hdr):
                hdr["Content-Type"] = "application/json"
        elif form is not None:
            kw["form"] = form
        elif multipart is not None:
            kw["multipart"] = multipart
        elif data is not None:
            kw["data"] = data
        r = await self.req.fetch(url, method=method, headers=hdr, timeout=timeout * 1000, fail_on_status_code=False, **kw)
        return Resp(r.status, (await r.body()).decode("utf-8", errors="replace"), dict(r.headers))

    async def fetch_bytes(self, url: str) -> tuple[bytes, str]:
        """下载一张远程图（不带登录态，免得把 cookie 发给图床）。"""
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            anon = await pw.request.new_context(user_agent=UA)
            try:
                r = await anon.get(url, timeout=45_000, fail_on_status_code=False)
                if r.status != 200:
                    raise PublishError(f"图片下载失败（HTTP {r.status}）：{url[:120]}")
                return await r.body(), r.headers.get("content-type", "")
            finally:
                await anon.dispose()


# ------------------------------------------------------------------ markdown
def split_front_matter(text: str) -> tuple[dict[str, str], str]:
    """`---` 包着的头部（只认 key: value 的单行）拆出来。"""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        return {}, text
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "-", "#")):
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip().strip("\"'")
    return meta, text[m.end():]


def md_to_html(md: str) -> str:
    try:
        import markdown
    except ImportError:
        raise PublishError(
            "服务器的 sau 环境里缺 markdown 包：uv pip install --python ~/tools/social-auto-upload/.venv/bin/python markdown"
        ) from None
    return markdown.markdown(md, extensions=["fenced_code", "tables", "sane_lists"], output_format="html")


def summarize(md: str, limit: int = 120) -> str:
    """摘要：去掉图片、链接、符号的前 limit 个字。"""
    t = IMG_RE.sub("", md)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"```.*?```", "", t, flags=re.S)
    t = re.sub(r"[#>*`|_~-]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit]


Uploader = Callable[[bytes, str, str], Awaitable[str]]  # (内容, mime, 文件名) → 平台上的图片地址


async def load_image(sess: Session, src: str, assets_dir: Path | None) -> tuple[bytes, str, str]:
    """把 Markdown 里的一个图片地址读成 (字节, mime, 文件名)。本地路径只许在 assets_dir 里面。"""
    if re.match(r"https?://", src):
        data, ctype = await sess.fetch_bytes(src)
        ext = Path(src.split("?")[0]).suffix.lower()
        mime = ctype.split(";")[0].strip() if ctype.startswith("image/") else IMG_EXT.get(ext, "image/jpeg")
        return data, mime, "image" + (ext if ext in IMG_EXT else ".jpg")
    if src.startswith("data:"):
        raise PublishError("暂不支持 data: 内嵌图片")
    if assets_dir is None:
        raise PublishError(f"本地图片 {src} 没有可用的素材目录")
    base = assets_dir.resolve()
    p = (base / src).resolve() if not Path(src).is_absolute() else Path(src).resolve()
    if base != p and base not in p.parents:
        raise PublishError(f"图片路径跑出了素材目录：{src}")
    if not p.is_file():
        raise PublishError(f"图片文件不存在：{src}")
    mime = IMG_EXT.get(p.suffix.lower())
    if not mime:
        raise PublishError(f"不认识的图片格式：{p.suffix}")
    return p.read_bytes(), mime, p.name


async def rehost_images(sess: Session, art: Article, md: str, upload: Uploader, skip_hosts: tuple[str, ...]) -> str:
    """Markdown 里的每张图传到平台自己的图床，换成平台地址。传不上的保留原地址并记一条警告。"""
    done: dict[str, str] = {}
    for m in IMG_RE.finditer(md):
        src = m.group(2)
        if src in done or any(h in src for h in skip_hosts):
            continue
        try:
            data, mime, name = await load_image(sess, src, art.assets_dir)
            done[src] = await upload(data, mime, name)
        except PublishError as exc:
            art.warnings.append(f"图片没传上去，保留原地址：{exc}")
        except Exception as exc:  # noqa: BLE001 -- 一张图失败不该拖垮整篇
            art.warnings.append(f"图片没传上去，保留原地址：{src[:80]}（{exc}）")
    if not done:
        return md
    return IMG_RE.sub(lambda m: m.group(0).replace(m.group(2), done[m.group(2)]) if m.group(2) in done else m.group(0), md)
