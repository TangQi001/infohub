"""国内平台关键词搜索（2026-10-10，替掉 xiaohongshu-mcp 和 MediaCrawler）。

做法一样：用一个登录好的号（浏览器会话模块的保险箱里）打开平台自己的搜索页，
**不自己拼接口、不算签名**，只读页面自己发出去的那个搜索请求的 JSON 返回——平台改签名算法也不怕，
改的是页面结构或接口字段才要跟着改这里。

每个平台一个 Adapter：搜索页地址、要截的接口、把返回解析成条目。小红书另外可以开几条详情页拿正文和时间
（标题像在求助的才开，每开一条都是一次真实访问，登录的那个号会被记账）。

用哪个号搜：这个平台上标识（key）叫 radar 的号优先，没有就用管理员的默认号；都没有就不登录去搜
（B 站不登录也能搜，小红书、快手不行）。搜索号最好单独一个——搜得多了被风控，别连累发布用的号。
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import quote

from ...collectors.base import EntryDraft, TransientFetchError
from . import runtime

log = logging.getLogger("infohub.search")
DEBUG = bool(os.environ.get("INFOHUB_SEARCH_DEBUG"))

_WS = re.compile(r"\s+")
_TAG = re.compile(r"<[^>]+>")
# 正文里偶尔留联系方式；只存内容，不存人
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_CONTACT = re.compile(r"(微信|vx|wx|v信|QQ|qq)\s*[:：]?\s*[A-Za-z0-9_-]{5,}")
# 标题像「在找东西 / 求帮忙 / 嫌麻烦」才值得开详情
ASK = re.compile(r"有没有|有无|求|推荐|怎么|如何|谁能|谁会|哪里|有偿|付费|定制|代做|太麻烦|好麻烦|救命|能不能|可以.{0,4}吗|\?|？")


def clean(text: Any, limit: int = 3000) -> str:
    return _WS.sub(" ", _TAG.sub("", str(text or ""))).strip()[:limit]


def redact(text: str) -> str:
    return _CONTACT.sub(r"\1[已隐藏]", _PHONE.sub("[手机]", text))


def _ts(v: Any) -> datetime | None:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    if n > 1e12:
        n /= 1000
    return datetime.fromtimestamp(n, timezone.utc) if n > 1e9 else None


@dataclass
class Hit:
    id: str
    title: str
    url: str
    author: str | None = None
    desc: str = ""
    at: datetime | None = None
    stats: dict[str, Any] = field(default_factory=dict)
    token: str = ""  # 小红书开详情要的 xsec_token


@dataclass(frozen=True)
class Adapter:
    platform: str          # 和 social_accounts.platform 一样
    label: str
    search_url: Callable[[str], str]
    api: str               # 要截的接口路径片段
    parse: Callable[[dict], list[Hit]]
    needs_login: bool
    # 首页是服务端直接渲染的（B 站）：没有搜索请求可截，从页面上的卡片读。返回 [{id,title,url,author,date,play}]。
    dom: str = ""


# ------------------------------------------------------------------ 小红书
def _g(d: dict, snake: str) -> Any:
    """小红书接口返回 snake_case，页面里的初始状态是 camelCase：两种都认。"""
    camel = re.sub(r"_(\w)", lambda m: m.group(1).upper(), snake)
    return d.get(snake) if d.get(snake) is not None else d.get(camel)


def _xhs_parse(data: dict) -> list[Hit]:
    out = []
    for it in ((data.get("data") or {}).get("items") or []):
        card = _g(it, "note_card") or {}
        nid, tok = it.get("id"), _g(it, "xsec_token") or ""
        title = clean(_g(card, "display_title") or card.get("title"), 200)
        if not nid or not title or (_g(it, "model_type") or "note") != "note":
            continue
        inter = _g(card, "interact_info") or {}
        out.append(Hit(
            id=nid, title=title, token=tok,
            url=(f"https://www.xiaohongshu.com/explore/{nid}?xsec_token={tok}&xsec_source=pc_search" if tok
                 else f"https://www.xiaohongshu.com/explore/{nid}"),
            author=clean((card.get("user") or {}).get("nickname") or _g(card.get("user") or {}, "nick_name"), 60) or None,
            stats={"赞": _g(inter, "liked_count"), "评论": _g(inter, "comment_count"), "收藏": _g(inter, "collected_count")},
        ))
    return out


# ------------------------------------------------------------------ 抖音
def _dy_parse(data: dict) -> list[Hit]:
    out = []
    for it in data.get("data") or []:
        aw = it.get("aweme_info") or {}
        if not aw:
            for sub in it.get("aweme_mix_info", {}).get("mix_items") or []:
                aw = sub
                break
        aid = aw.get("aweme_id")
        title = clean(aw.get("desc"), 200)
        if not aid or not title:
            continue
        st = aw.get("statistics") or {}
        out.append(Hit(
            id=str(aid), title=title, url=f"https://www.douyin.com/video/{aid}",
            author=clean((aw.get("author") or {}).get("nickname"), 60) or None, at=_ts(aw.get("create_time")),
            stats={"赞": st.get("digg_count"), "评论": st.get("comment_count"), "收藏": st.get("collect_count")},
        ))
    return out


# ------------------------------------------------------------------ B 站
def _bili_parse(data: dict) -> list[Hit]:
    d = data.get("data") or {}
    items = d.get("result") or []
    if items and isinstance(items[0], dict) and "result_type" in items[0]:  # search/all 返回按类型分组
        items = next((g.get("data") or [] for g in items if g.get("result_type") == "video"), [])
    out = []
    for it in items:
        bvid = it.get("bvid")
        title = clean(it.get("title"), 200)
        if not bvid or not title:
            continue
        out.append(Hit(
            id=bvid, title=title, url=f"https://www.bilibili.com/video/{bvid}",
            author=clean(it.get("author"), 60) or None, desc=clean(it.get("description"), 800), at=_ts(it.get("pubdate")),
            stats={"播放": it.get("play"), "弹幕": it.get("danmaku"), "收藏": it.get("favorites")},
        ))
    return out


# ------------------------------------------------------------------ 快手
def _ks_parse(data: dict) -> list[Hit]:
    feeds = (((data.get("data") or {}).get("visionSearchPhoto") or {}).get("feeds")) or []
    out = []
    for f in feeds:
        ph, au = f.get("photo") or {}, f.get("author") or {}
        pid = ph.get("id")
        title = clean(ph.get("caption") or ph.get("originCaption"), 200)
        if not pid or not title:
            continue
        out.append(Hit(
            id=pid, title=title, url=f"https://www.kuaishou.com/short-video/{pid}",
            author=clean(au.get("name"), 60) or None, at=_ts(ph.get("timestamp")),
            stats={"赞": ph.get("realLikeCount") or ph.get("likeCount"), "播放": ph.get("viewCount")},
        ))
    return out


XHS_STATE = """() => {
  const s = window.__INITIAL_STATE__ && window.__INITIAL_STATE__.search;
  let f = s && s.feeds; f = f && (f._value || f.value || f);
  return {data: {items: JSON.parse(JSON.stringify(Array.isArray(f) ? f : []))}};
}"""

ADAPTERS: dict[str, Adapter] = {
    "xiaohongshu": Adapter(
        "xiaohongshu", "小红书",
        lambda q: f"https://www.xiaohongshu.com/search_result?keyword={quote(q)}&source=web_explore_feed",
        "/search/notes", _xhs_parse, True),
    "douyin": Adapter(
        "douyin", "抖音", lambda q: f"https://www.douyin.com/search/{quote(q)}?type=video",
        "/aweme/v1/web/search/item/", _dy_parse, False),
    "bilibili": Adapter(
        "bilibili", "B站", lambda q: f"https://search.bilibili.com/video?keyword={quote(q)}&order=pubdate",
        "/x/web-interface/wbi/search/type", _bili_parse, False, dom=r"""() =>
          [...document.querySelectorAll('.bili-video-card')].map(c => {
            const a = c.querySelector('a[href*="/video/BV"]');
            const m = a && a.href.match(/BV[0-9A-Za-z]+/);
            const q = s => (c.querySelector(s) || {}).textContent || '';
            const t = c.querySelector('.bili-video-card__info--tit');
            return m && {id: m[0], title: (t && (t.title || t.textContent)) || '', author: q('.bili-video-card__info--author'),
                         date: q('.bili-video-card__info--date'), play: q('.bili-video-card__stats--item')};
          }).filter(Boolean)"""),
    "kuaishou": Adapter(
        "kuaishou", "快手", lambda q: f"https://www.kuaishou.com/search/video?searchKey={quote(q)}",
        "/graphql", _ks_parse, True),
}
# 搜索源 external_id 里的平台写法（social_search 源是「平台:搜索词」）。
ALIASES = {"xhs": "xiaohongshu", "dy": "douyin", "bili": "bilibili", "ks": "kuaishou", **{k: k for k in ADAPTERS}}


class SearchSession:
    """一个平台、一轮：开一个浏览器，按顺序搜几个词。async with 用。"""

    def __init__(self, platform: str, state: dict | None, *, headless: bool = False) -> None:
        self.ad = ADAPTERS[platform]
        self.state = state
        self.headless = headless
        self._cm = None
        self.ctx = None

    async def __aenter__(self) -> "SearchSession":
        if self.ad.needs_login and not self.state:
            raise TransientFetchError(f"{self.ad.label}搜索要一个登录好的号：在「设置 → 发布 → 自媒体账号」加一个标识为 radar 的{self.ad.label}号并扫码")
        self._cm = runtime.browser(headless=self.headless)
        b = await self._cm.__aenter__()
        self.ctx = await runtime.new_context(b, self.state)
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._cm is not None:
            await self._cm.__aexit__(*exc)

    async def search(self, keyword: str, *, limit: int = 20, details: int = 0) -> list[Hit]:
        page = await self.ctx.new_page()
        caught: list[dict] = []

        async def on_response(resp: Any) -> None:
            if self.ad.api in resp.url and resp.request.method in ("GET", "POST"):
                if self.ad.platform == "kuaishou" and "visionSearchPhoto" not in (resp.request.post_data or ""):
                    return
                try:
                    caught.append(await resp.json())
                    if DEBUG:
                        d = caught[-1]
                        log.warning("caught %s keys=%s data=%s", resp.url[:120], list(d)[:8],
                                    str(d.get("data"))[:300] if isinstance(d, dict) else "")
                except Exception:  # noqa: BLE001 - 不是 JSON 的（预检、图片）跳过
                    pass

        page.on("response", on_response)
        try:
            # A wall is a redirect: xiaohongshu sends the tab to
            # /website-login/error?...&error_code=300012, and goto() raises
            # ERR_ABORTED on that interruption. Swallowing it lets _wall_check
            # below read the final URL and say *why* instead of the caller
            # reporting a generic "15 秒没出结果".
            from patchright.async_api import Error as PlaywrightError  # 和 runtime.py 一样，用到才 import

            try:
                await page.goto(self.ad.search_url(keyword), wait_until="domcontentloaded", timeout=60000)
            except PlaywrightError as exc:
                if "ERR_ABORTED" not in str(exc):
                    raise
            await self._wall_check(page)
            if self.ad.dom:
                await page.wait_for_timeout(3000)
                rows = await page.evaluate(self.ad.dom)
                if not rows:
                    await self._wall_check(page)
                    raise TransientFetchError(f"{self.ad.label}搜索页上没读到结果卡片（可能要验证，或页面改版了）")
                return [Hit(id=r["id"], title=clean(r["title"], 200), url=f"https://www.bilibili.com/video/{r['id']}",
                            author=clean(r.get("author"), 60) or None, stats={"播放": clean(r.get("play"), 20)},
                            desc=clean(r.get("date"), 30) and f"发布于 {clean(r.get('date'), 30)}")
                        for r in rows if r.get("title")][:limit]
            if self.ad.platform == "xiaohongshu":
                # 第一页是服务端渲染进 __INITIAL_STATE__ 的，没有搜索请求可截：切到「最新」会发一次；
                # 切不过去就读页面里的初始状态（综合排序）。
                await page.wait_for_timeout(2500)
                await self._xhs_latest(page, caught)
                if not caught:
                    caught.append(await page.evaluate(XHS_STATE))
            for _ in range(30):  # 最多等 15 秒第一页结果
                if caught:
                    break
                await page.wait_for_timeout(500)
            if not caught or not any(self.ad.parse(d) for d in caught):
                await self._wall_check(page)
                raise TransientFetchError(f"{self.ad.label}搜索页 15 秒没出结果（可能被风控、要验证，或页面改版了）")
            hits: list[Hit] = []
            seen: set[str] = set()
            for data in caught:
                for h in self.ad.parse(data):
                    if h.id not in seen:
                        seen.add(h.id)
                        hits.append(h)
            hits = hits[:limit]
            if self.ad.platform == "xiaohongshu" and details:
                await self._xhs_details(hits, details)
            return hits
        finally:
            await page.close()

    async def _wall_check(self, page: Any) -> None:
        url = page.url
        # 小红书的 IP 风控：不是「重新扫码」能解决的。它会把人甩到
        # /website-login/error?...&error_code=300012&error_msg=IP 存在风险，
        # 虽然 URL 里带 /website-login/，但登录态是好的，换号也没用——要换出口 IP。
        # 先认这一条，别让用户白折腾一次扫码。
        if "error_code=300012" in url or "IP%E5%AD%98%E5%9C%A8%E9%A3%8E%E9%99%A9" in url:
            raise TransientFetchError(
                f"{self.ad.label}按出口 IP 判定风险，拒绝了搜索（平台错误码 300012），"
                "登录态是好的；换一个出口 IP / 代理节点后再搜"
            )
        if any(s in url for s in ("/login", "passport.", "captcha", "verify")):
            raise TransientFetchError(f"{self.ad.label}要求登录或验证（停在 {url[:80]}），去账号页重新扫码")

    async def _xhs_latest(self, page: Any, caught: list[dict]) -> None:
        """小红书默认按综合排，点「筛选 → 最新」收一页；点不到就留给调用方读综合的结果。"""
        try:
            before = len(caught)
            await page.get_by_text("筛选", exact=True).first.hover(timeout=5000)
            await page.wait_for_timeout(800)
            # 弹出的筛选面板里「最新」有两处匹配（排序项 + 别的标签），从后往前试，强制点（面板一挪鼠标就收起）。
            opts = page.get_by_text("最新", exact=True)
            for i in reversed(range(await opts.count())):
                try:
                    await opts.nth(i).click(timeout=3000, force=True)
                except Exception:  # noqa: BLE001
                    continue
                for _ in range(16):
                    if len(caught) > before:
                        del caught[:before]  # 只要「最新」那一页
                        return
                    await page.wait_for_timeout(500)
        except Exception as exc:  # noqa: BLE001
            log.info("xhs: couldn't switch to latest (%s), keeping default order", type(exc).__name__)

    async def _xhs_details(self, hits: list[Hit], n: int) -> None:
        opened = 0
        for h in hits:
            if opened >= n or not h.token or not ASK.search(h.title):
                continue
            opened += 1
            await asyncio.sleep(4 + random.random() * 6)
            page = await self.ctx.new_page()
            try:
                await page.goto(h.url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(2000)
                # 详情是浮层，正文和日期都在页面上（2026-10 起不再有 __INITIAL_STATE__）。
                await page.locator("#detail-desc").first.wait_for(timeout=10000)
                desc = await page.locator("#detail-desc").first.inner_text()
                date = await page.locator(".note-content .date").first.inner_text(timeout=3000)
                h.desc = clean(redact(desc), 1500)
                h.at = xhs_date(date) or h.at
            except Exception as exc:  # noqa: BLE001 - 这条只留标题
                log.info("xhs detail %s failed: %s", h.id, exc)
            finally:
                await page.close()


_REL = re.compile(r"(\d+)\s*(分钟|小时|天)前")


def xhs_date(text: str, now: datetime | None = None) -> datetime | None:
    """小红书详情上的日期：2026-05-29 / 05-29 / 3天前 / 5小时前 / 昨天 12:30 / 今天 08:00 / 刚刚，后面可能跟地区。"""
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Shanghai")
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    s = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    if s.startswith("刚刚"):
        return now.astimezone(timezone.utc)
    if (m := _REL.search(s)):
        n, unit = int(m.group(1)), m.group(2)
        delta = {"分钟": timedelta(minutes=n), "小时": timedelta(hours=n), "天": timedelta(days=n)}[unit]
        return (now - delta).astimezone(timezone.utc)
    for word, days in (("今天", 0), ("昨天", 1), ("前天", 2)):
        if s.startswith(word):
            hm = re.search(r"(\d{1,2}):(\d{2})", s)
            d = (now - timedelta(days=days)).replace(hour=int(hm.group(1)) if hm else 12,
                                                     minute=int(hm.group(2)) if hm else 0, second=0, microsecond=0)
            return d.astimezone(timezone.utc)
    if (m := re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)):
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, tzinfo=tz).astimezone(timezone.utc)
    if (m := re.match(r"(\d{1,2})-(\d{1,2})", s)):
        d = datetime(now.year, int(m.group(1)), int(m.group(2)), 12, tzinfo=tz)
        if d > now:
            d = d.replace(year=now.year - 1)
        return d.astimezone(timezone.utc)
    return None


def to_drafts(platform: str, keyword: str, hits: list[Hit], *, id_prefix: str) -> list[EntryDraft]:
    ad = ADAPTERS[platform]
    out = []
    for h in hits:
        stats = "，".join(f"{k} {v}" for k, v in h.stats.items() if v not in (None, ""))
        d = EntryDraft(
            external_id=f"{id_prefix}{h.id}",
            title=h.title,
            url=h.url,
            author=h.author,
            content_text=clean(f"[{ad.label} · 搜「{keyword}」] {h.title}。{h.desc} " + (f"({stats})" if stats else "")),
        )
        if h.at:
            d.published_at = h.at
        out.append(d)
    return out


if __name__ == "__main__":  # 调试：python -m app.modules.browser.search <平台> <词> [storage_state.json]
    import json
    import sys

    async def _main() -> None:
        runtime.pick_browsers()
        runtime.ensure_display()
        st = json.load(open(sys.argv[3])) if len(sys.argv) > 3 else None
        async with SearchSession(sys.argv[1], st) as s:
            hits = await s.search(sys.argv[2], limit=10, details=1)
        for h in hits:
            print(h.at, h.author, "|", h.title[:60], "|", h.stats, "|", h.desc[:60])
        print(len(hits), "hits")

    asyncio.run(_main())
