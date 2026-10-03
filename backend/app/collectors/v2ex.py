"""V2EX 节点最新主题，给需求雷达用。

用 V2EX 公开的 v1 接口 /api/topics/show.json?node_name=…，不用登录。一个节点一次返回最新
约 20 个主题，含正文。实测（2026-09-30）：服务器直连 v2ex.com 不通，走出网代理 200。

external_id 写成 `节点名[:过滤]`：

    qna:ask          问与答，只留像「求工具 / 有偿 / 有没有」的
    outsourcing      外包节点，全收
    jobs:gig         酷工作，只留外包 / 兼职 / 项目合作，不要全职招聘

「求职、内推」这类找工作的人一律不要：需求雷达找的是付钱的人。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

import httpx

from ..models import Feed
from .base import Collector, EntryDraft, TransientFetchError, http_client

API = "https://www.v2ex.com/api/topics/show.json"

ASK = re.compile(
    r"(?<!请)求|有偿|付费|收费|悬赏|外包|找人|接单|代做|代写|定制|有没有|有无|"
    r"有什么.{0,6}(工具|软件|插件|服务)|(工具|软件|插件|脚本|服务|app).{0,6}(推荐|求推荐)|"
    r"推荐.{0,6}(工具|软件|插件|服务|app)|谁能做|谁会做|多少钱|报价|愿意付|花钱",
    re.I,
)
GIG = re.compile(r"外包|兼职|零活|接单|临时|短期|项目合作|合作开发|找人|自由职业|远程.{0,4}(兼职|合作)|求", re.I)
JOB_SEEKER = re.compile(r"求职|求内推|内推|简历|待业|找工作|求机会")
FILTERS = {"all": None, "ask": ASK, "gig": GIG}

_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def _text(html: str | None) -> str:
    return _WS.sub(" ", _TAGS.sub(" ", html or "")).strip()


class V2exCollector(Collector):
    kind = "v2ex"
    # V2EX 的公开接口按 IP 限 120 次/小时，几个节点一轮远到不了
    pace_seconds = 3.0

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        node, _, mode = (feed.external_id or "").strip().partition(":")
        node, mode = node.strip(), (mode.strip().lower() or "all")
        if not node:
            raise ValueError("V2EX 源要填节点名，例如 qna:ask、outsourcing、jobs:gig")
        if mode not in FILTERS:
            raise ValueError(f"不认识的过滤 {mode!r}，可用：{', '.join(FILTERS)}")
        if not feed.site_url:
            feed.site_url = f"https://www.v2ex.com/go/{node}"

        try:
            with http_client(timeout=30) as client:
                resp = client.get(API, params={"node_name": node})
        except httpx.TransportError as exc:
            # 出网代理偶尔断一下（实测一小时里几十次 SSL EOF），不该累计到自动停用
            raise TransientFetchError(f"连接 V2EX 失败：{exc}") from exc
        if resp.status_code in (403, 429):
            raise TransientFetchError(f"V2EX 拒绝了请求（{resp.status_code}），下一轮再试")
        resp.raise_for_status()
        topics = resp.json()
        if not isinstance(topics, list):
            raise ValueError(f"V2EX 返回的不是主题列表：{str(topics)[:200]}")

        pattern = FILTERS[mode]
        drafts: list[EntryDraft] = []
        for t in topics:
            title = (t.get("title") or "").strip()
            if not t.get("id") or not title or JOB_SEEKER.search(title):
                continue
            if pattern is not None and not pattern.search(title):
                continue
            body = _text(t.get("content_rendered") or t.get("content"))[:1500]
            draft = EntryDraft(
                external_id=f"v2ex:{t['id']}",
                title=title,
                url=t.get("url") or f"https://www.v2ex.com/t/{t['id']}",
                author=(t.get("member") or {}).get("username"),
                content_html=t.get("content_rendered") or None,
                content_text=f"[V2EX · {node}] {title}。{body} (回复 {t.get('replies') or 0})",
            )
            if t.get("created"):
                draft.published_at = datetime.fromtimestamp(t["created"], timezone.utc)
            drafts.append(draft)
        return drafts
