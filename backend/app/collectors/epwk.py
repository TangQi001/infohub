"""一品威客任务大厅，给需求雷达用。

国内的外包悬赏平台，任务列表匿名可看：每条是一个真付钱的需求，带预算和投标人数。
只能看第一页——实测（2026-09-30）翻到 /page2.html 会被 302 到登录页，所以一个分类
一轮就是一页（约 20~30 条）。国内站，直连；走出网代理反而不通。

external_id 是任务大厅的分类路径，留空或填 all 表示总列表：

    all                  全部任务
    qtkf                 其他软件开发
    zhinengtidingzhi     智能体定制
    aigc                 AIGC 技术

只留软件 / AI / 工具类、还在招标的；按任务号取最新的几条去开详情拿需求描述。
正文里的手机号、微信号会被抹掉。
"""
from __future__ import annotations

import html as htmllib
import random
import re
import time

import httpx

from ..config import settings
from ..models import Feed
from .base import USER_AGENT, Collector, EntryDraft, TransientFetchError

BASE = "https://task.epwk.com"

SOFTWARE = re.compile(
    r"开发|软件|APP|app|小程序|网站|网页|系统|AI|AIGC|智能|爬虫|脚本|自动|数据|程序|H5|公众号|小游戏|"
    r"插件|接口|ERP|CRM|工具|采集|机器人|智能体|平台"
)
_ITEM_A = re.compile(r'href="https://task\.epwk\.com/(\d+)/"[^>]*title="([^"]+)"')
_ITEM_B = re.compile(r'title="([^"]+)"[^>]*href="https://task\.epwk\.com/(\d+)/"')
_PRICE = re.compile(r'class="price"[^>]*>([^<]+)')
_STATUS = re.compile(r'class="status"[^>]*>([^<]+)')
_COUNTS = re.compile(r"<span[^>]*>(\d+)人</span>")
_DESC = re.compile(r'class="desc novisible"[^>]*>([\s\S]*?)</div>')
_META_DESC = re.compile(r'name="description" content="([^"]+)"')
_WALL = re.compile(r"请完成验证|安全验证|拖动滑块|滑块验证|人机验证|访问频繁|操作频繁")
_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_CONTACT = re.compile(r"(微信|vx|wx|weixin|QQ|qq|扣扣|电话|手机)\s*[:：]?\s*[A-Za-z0-9_-]{5,}")


def _text(fragment: str) -> str:
    text = htmllib.unescape(_TAGS.sub(" ", fragment))
    text = _CONTACT.sub(r"\1[已隐藏]", _PHONE.sub("[手机]", text))
    return _WS.sub(" ", text).strip()


class EpwkCollector(Collector):
    kind = "epwk"
    pace_seconds = 6.0
    timeout = 30.0
    min_gap_key = "epwk_interval_minutes"

    def __init__(self, details_per_category: int = 8) -> None:
        self.details = max(0, details_per_category)

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        path = (feed.external_id or "").strip().strip("/")
        url = f"{BASE}/" if path in ("", "all") else f"{BASE}/{path}/"
        if not feed.site_url:
            feed.site_url = url

        # 这个站的两条路都会挂，而且挂的是哪条会变：
        # 2026-09-30 实测直连通、走代理不通，所以原来写死直连；
        # 2026-11-01 反过来——直连 ConnectTimeout（8/8），走代理 200（8/8）。
        # 不再猜：先按配置的代理走，不通再退回直连；哪条通了本轮就记住，
        # 后面几条任务详情都用它，不会每条都白等一次 connect 超时。
        client = self._client(proxy_ok=None)
        page = self._get(client, url)
        if page is None:  # 主路失败，换另一条再试一次
            client.close()
            client = self._client(proxy_ok=not (settings.proxy_or_none is not None))
            page = self._get(client, url)
        tasks: dict[str, dict] = {}
        for block in page.split('class="itemblock"')[1:]:
            m = _ITEM_A.search(block)
            task_id, title = (m.group(1), m.group(2)) if m else (None, None)
            if not m:
                m = _ITEM_B.search(block)
                if m:
                    title, task_id = m.group(1), m.group(2)
            if not task_id or task_id in tasks:
                continue
            counts = _COUNTS.findall(block)
            tasks[task_id] = {
                "title": _WS.sub(" ", htmllib.unescape(title)).strip(),
                "price": (_PRICE.search(block) or [None, None])[1],
                "status": (_STATUS.search(block) or [None, None])[1],
                "views": counts[0] if counts else None,
                "bids": counts[1] if len(counts) > 1 else None,
            }

        wanted = sorted(
            (tid for tid, t in tasks.items()
             if SOFTWARE.search(t["title"]) and (not t["status"] or re.search(r"投标|招标", t["status"]))),
            key=int, reverse=True,
        )
        drafts: list[EntryDraft] = []
        try:
            for index, task_id in enumerate(wanted):
                t = tasks[task_id]
                desc = ""
                if index < self.details:
                    time.sleep(self.pace_seconds * (0.6 + random.random() * 0.8))
                    detail = self._get(client, f"{BASE}/{task_id}/")
                    if detail:
                        m = _DESC.search(detail) or _META_DESC.search(detail)
                        desc = _text(m.group(1))[:1200] if m else ""
                price = (t["price"] or "未标").strip()
                drafts.append(EntryDraft(
                    external_id=f"epwk:{task_id}",
                    title=t["title"][:200],
                    url=f"{BASE}/{task_id}/",
                    content_text=(
                        f"[一品威客 · {path or 'all'}] {t['title']}。{desc} 预算 {price}，"
                        f"{(t['status'] or '').strip()}，浏览 {t['views'] or '?'}，投标 {t['bids'] or '?'} 人"
                    ),
                ))
        finally:
            client.close()
        return drafts

    @staticmethod
    def _client(*, proxy_ok: bool | None) -> httpx.Client:
        """proxy_ok=None 表示「按配置走代理，没配就直连」；False 强制直连。"""
        proxy = settings.proxy_or_none if proxy_ok is not False else None
        return httpx.Client(
            timeout=EpwkCollector.timeout, follow_redirects=True, proxy=proxy,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9"},
        )

    @staticmethod
    def _get(client: httpx.Client, url: str) -> str | None:
        """拿到页面文本；连不上返回 None（交给调用方换一条路），被拦则抛 TransientFetchError。"""
        try:
            resp = client.get(url)
        except httpx.TransportError:
            return None  # 连接层失败：可能只是这条路不通，让调用方试另一条
        final = str(resp.url)
        if final != url and re.search(r"login|passport|verify|captcha", final, re.I):
            raise TransientFetchError(f"一品威客把请求转到了 {final}（登录或验证页），下一轮再试")
        if resp.status_code in (403, 429):
            raise TransientFetchError(f"一品威客拒绝了请求（{resp.status_code}）")
        resp.raise_for_status()
        if _WALL.search(resp.text[:60000]):
            raise TransientFetchError("一品威客出了验证页，下一轮再试")
        return resp.text
