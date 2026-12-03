"""审美专栏里要开浏览器的站点（目前只有 Dribbble），在 browser 容器里抓（2026-11-25）。

Dribbble 没有 RSS；/shots/popular 先回一个 202 的人机校验页，无头浏览器过不去（页面一直是空壳），
有头浏览器（Xvfb）等十来秒就放行，拿到 24 张热门作品卡片。所以这里固定用有头模式，不跟发布的
headless 开关走。何时抓由 collectors/design.is_due 决定（和 worker 里 Behance / Awwwards 同一个钟点）。

详情页取不到描述（渲染很慢、结构常变），所以每条只有标题、作者、点赞数和封面图；标题照常进后台翻译。
"""
from __future__ import annotations

import asyncio
import logging
import time

from sqlalchemy import select

from ...collectors import design as design_sites
from ...collectors.base import Collector, EntryDraft, TransientFetchError, run_collector
from ...config import settings
from ...db import session_scope
from ...models import Feed, FeedKind
from ...services import runtime_settings
from .runtime import browser, new_context

log = logging.getLogger("infohub.design")

POPULAR = "https://dribbble.com/shots/popular"
RETRY_SECONDS = 3600
_retry_at: dict[int, float] = {}

_EXTRACT = """() => [...document.querySelectorAll('.shot2-item[data-id]')].map(el => {
  const img = el.querySelector('.shot2-item-thumbnail img') || el.querySelector('img');
  // 首屏几张是 srcset，往下的懒加载卡片只有 data-srcset；视频作品退到 poster。
  // 取不超过 1200px 宽的最大一档：2048 档太大，墙上用不着。
  let best = img ? (img.currentSrc || img.getAttribute('src') || img.getAttribute('data-src') || '') : '';
  if (!best) {
    const v = el.querySelector('video');
    best = v ? (v.getAttribute('poster') || v.getAttribute('data-poster') || '') : '';
  }
  let bestW = 0;
  const srcset = img ? (img.getAttribute('srcset') || img.getAttribute('data-srcset') || '') : '';
  for (const part of srcset.split(',')) {
    const [u, w] = part.trim().split(/\\s+/);
    const n = parseInt(w || '0', 10);
    if (u && n <= 1200 && n > bestW) { best = u; bestW = n; }
  }
  if (best.startsWith('data:')) best = '';
  // 懒加载卡片的 src 是模板「resize={width}x{height}」，换成实际宽度。
  best = best.replace(/resize=\\{width\\}x\\{height\\}/, 'resize=1200x');
  const link = el.querySelector('a[href*="/shots/"]');
  const title = (el.querySelector('.shot2-item-thumbnail__title')?.textContent || img?.alt || '').trim();
  const author = (el.querySelector('.shot2-item-details__user-name')?.textContent || '').trim();
  const likes = (el.querySelector('[data-shot-like-count]')?.textContent || '').trim();
  return { id: el.getAttribute('data-id'), href: link ? link.href : '', title, author, likes, image: best };
})"""


class _Result(Collector):
    kind = "design"

    def __init__(self, outcome: list[EntryDraft] | Exception) -> None:
        self.outcome = outcome

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


async def dribbble_popular() -> list[EntryDraft]:
    async with browser(headless=False, proxy=settings.proxy_or_none) as b:
        ctx = await new_context(b)
        page = await ctx.new_page()
        await page.goto(POPULAR, wait_until="domcontentloaded", timeout=60_000)
        try:
            await page.wait_for_selector('.shot2-item a[href*="/shots/"]', timeout=45_000)
        except Exception as exc:  # noqa: BLE001 - 校验页没放行
            raise TransientFetchError("Dribbble 的人机校验没有放行，下一次再试") from exc
        cards = await page.evaluate(_EXTRACT)
    drafts: list[EntryDraft] = []
    for c in cards:
        if not c.get("id") or not c.get("href") or not c.get("image"):
            continue
        bits = [f"作者：{c['author']}" if c.get("author") else "", f"{c['likes']} 个赞" if c.get("likes") else ""]
        meta = " · ".join(b for b in bits if b)
        drafts.append(EntryDraft(
            external_id=f"dribbble:{c['id']}",
            title=c.get("title") or f"Dribbble #{c['id']}",
            url=c["href"],
            author=c.get("author") or None,
            content_html=design_sites.card_html(c["image"], meta),
            content_text=meta or None,
        ))
    if not drafts:
        raise TransientFetchError("Dribbble 页面打开了，但没认出作品卡片（页面结构可能变了）")
    await asyncio.to_thread(design_sites.cache_covers, [draft.content_html for draft in drafts])
    return drafts


async def design_pass() -> int:
    """到点的浏览器站点各抓一轮。返回新增条数。"""
    with session_scope() as db:
        conf = runtime_settings.load(db)
        due = [f.id for f in db.execute(
            select(Feed).where(Feed.kind == FeedKind.design, Feed.is_active.is_(True)).order_by(Feed.id)
        ).scalars()
            if design_sites.browser_only(f) and design_sites.is_due(f, conf) and _retry_at.get(f.id, 0) <= time.time()]
    total = 0
    for fid in due:
        try:
            outcome: list[EntryDraft] | Exception = await dribbble_popular()
        except TransientFetchError as exc:
            outcome = exc
        except Exception as exc:  # noqa: BLE001 - 浏览器起不来、页面超时：记成暂时不可用，一小时后再试
            outcome = TransientFetchError(f"{type(exc).__name__}: {str(exc)[:300]}")
        if isinstance(outcome, Exception):
            _retry_at[fid] = time.time() + RETRY_SECONDS
            log.warning("design feed=%s failed: %s", fid, outcome)
        with session_scope() as db:
            feed = db.get(Feed, fid)
            if feed is not None:
                total += run_collector(db, _Result(outcome), feed)
    return total
