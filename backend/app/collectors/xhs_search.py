"""小红书关键词搜索，给需求雷达用。

小红书没有公开接口，这里借 xiaohongshu-mcp（Apache-2.0）的 HTTP 接口：它开一个登录过的
浏览器去搜，把结果整理成 JSON。它是单独跑的边车（部署见 ops/xhs-mcp/README.md），
这里只填它的地址和口令（设置 → 需求雷达）。

external_id 就是搜索词。每个词取最近一周最新的一页（约 20 条）标题；标题像在求助的
（有没有 / 求推荐 / 太麻烦……）再开详情页取正文，每个词最多开几条，由设置控制——
每开一条就是一次真实的页面访问，登录的那个号会被记账。

实测（2026-09-30）：边车用无头浏览器时，首页推荐和详情都能拿，唯独搜索页一直等不到
加载完成（上游 issue #610 同样现象）；换成有头浏览器跑在虚拟显示器上就正常。所以
ops 里的部署是 Xvfb + 有头模式。

未登录、登录过期、边车连不上，都记成「暂时不可用」而不是失败：这些要人去扫码或拉起服务，
自动停用这个源帮不上忙，本轮后面的词也不再请求。搜索页偶尔一次加载超时（实测 10 个词里
出现过 1 次）不算墙，接着搜下一个词；连续两个词都超时才停下本轮。
"""
from __future__ import annotations

import logging
import random
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

from ..models import Feed
from .base import Collector, EntryDraft, TransientFetchError, http_client

logger = logging.getLogger(__name__)

# 标题像「在找东西 / 求帮忙 / 嫌麻烦」才值得开详情
ASK = re.compile(
    r"有没有|有无|求|推荐|怎么|如何|谁能|谁会|哪里|有偿|付费|定制|代做|太麻烦|好麻烦|救命|能不能|可以.{0,4}吗|\?|？"
)
_WS = re.compile(r"\s+")
# 正文里偶尔留联系方式；只存内容，不存人
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_CONTACT = re.compile(r"(微信|vx|wx|v信|QQ|qq)\s*[:：]?\s*[A-Za-z0-9_-]{5,}")


def _clean(text: str | None, limit: int = 3000) -> str:
    return _WS.sub(" ", text or "").strip()[:limit]


def _redact(text: str) -> str:
    return _CONTACT.sub(r"\1[已隐藏]", _PHONE.sub("[手机]", text))


class _PageTimeout(Exception):
    """The sidecar answered 500: usually its page did not load in time."""


class XhsSearchCollector(Collector):
    kind = "xhs_search"
    # 边车一次开一个浏览器页面，一个词要十几秒到一分钟
    timeout = 180.0
    pace_seconds = 8.0
    min_gap_key = "xhs_search_interval_minutes"

    def __init__(self, base_url: str, token: str = "", details_per_query: int = 3) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.token = token.strip()
        self.details_per_query = max(0, details_per_query)
        self.walled: str | None = None
        self._login_checked = False
        self._consecutive_timeouts = 0

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        if not self.base_url:
            raise TransientFetchError("没填 xiaohongshu-mcp 地址（设置 → 需求雷达），这类源不抓取")
        if self.walled:
            raise TransientFetchError(f"本轮已停：{self.walled}")
        keyword = (feed.external_id or "").strip()
        if not keyword:
            raise ValueError("小红书搜索源要填搜索词")
        if not feed.site_url:
            feed.site_url = "https://www.xiaohongshu.com/search_result?keyword=" + quote(keyword, safe="")
        try:
            with http_client(timeout=self.timeout, url=self.base_url) as client:
                if self.token:
                    client.headers["Authorization"] = f"Bearer {self.token}"
                drafts = self._search(client, keyword)
            self._consecutive_timeouts = 0
            return drafts
        except _PageTimeout as exc:
            self._consecutive_timeouts += 1
            if self._consecutive_timeouts >= 2:
                self.walled = f"连续 {self._consecutive_timeouts} 个词搜索页都没加载出来，可能被风控"
            raise TransientFetchError(str(exc)) from exc
        except TransientFetchError as exc:
            self.walled = str(exc)
            raise

    def _call(self, client: httpx.Client, method: str, path: str, body: dict | None = None) -> dict:
        try:
            resp = client.request(method, self.base_url + path, json=body)
        except httpx.HTTPError as exc:
            raise TransientFetchError(f"连不上 xiaohongshu-mcp（{self.base_url}）：{exc}") from exc
        if resp.status_code == 401:
            raise TransientFetchError("xiaohongshu-mcp 口令不对（设置 → 需求雷达）")
        if resp.status_code >= 500:
            # 上游把超时、验证页、页面结构变化都报成 500 INTERNAL_ERROR，分不出来
            raise _PageTimeout(f"xiaohongshu-mcp 报错（{resp.status_code}），多半是页面没加载出来：{resp.text[:200]}")
        resp.raise_for_status()
        return resp.json()

    def _search(self, client: httpx.Client, keyword: str) -> list[EntryDraft]:
        if not self._login_checked:
            status = (self._call(client, "GET", "/api/v1/login/status").get("data") or {})
            if not status.get("is_logged_in"):
                raise TransientFetchError("小红书未登录或登录已过期，需要重新扫码（见 ops/xhs-mcp/README.md）")
            self._login_checked = True

        result = self._call(client, "POST", "/api/v1/feeds/search", {
            "keyword": keyword,
            "filters": {"sort_by": "最新", "publish_time": "一周内"},
        })
        feeds = (result.get("data") or {}).get("feeds") or []

        drafts: list[EntryDraft] = []
        opened = 0
        for item in feeds:
            note_id, token = item.get("id"), item.get("xsecToken")
            card = item.get("noteCard") or {}
            title = _clean(card.get("displayTitle"), 200)
            if not note_id or not title:
                continue
            counts = card.get("interactInfo") or {}
            desc, published = "", None
            if opened < self.details_per_query and token and ASK.search(title):
                opened += 1
                time.sleep(self.pace_seconds * (0.6 + random.random() * 0.8))
                try:
                    detail = self._call(client, "POST", "/api/v1/feeds/detail",
                                        {"feed_id": note_id, "xsec_token": token})
                except _PageTimeout:
                    detail = {}  # 这条只留标题，其余照收
                note = ((detail.get("data") or {}).get("data") or {}).get("note") or {}
                desc = _clean(_redact(note.get("desc") or ""), 1500)
                if note.get("time"):
                    published = datetime.fromtimestamp(note["time"] / 1000, timezone.utc)

            draft = EntryDraft(
                external_id=f"xhs:{note_id}",
                title=title,
                url=(f"https://www.xiaohongshu.com/explore/{note_id}?xsec_token={token}&xsec_source=pc_search"
                     if token else f"https://www.xiaohongshu.com/explore/{note_id}"),
                author=_clean((card.get("user") or {}).get("nickname"), 60) or None,
                content_text=_clean(
                    f"[小红书 · 搜「{keyword}」] {title}。{desc} "
                    f"(赞 {counts.get('likedCount', '?')}, 评论 {counts.get('commentCount', '?')}, "
                    f"收藏 {counts.get('collectedCount', '?')})"
                ),
            )
            if published:
                draft.published_at = published
            drafts.append(draft)
        logger.info("xhs_search %r: %d notes, %d details", keyword, len(drafts), opened)
        return drafts
