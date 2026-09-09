"""Domestic-platform collector, driving a MediaCrawler sidecar.

小红书 / 抖音 / 快手 / B站 / 微博 / 贴吧 / 知乎 have no feeds and no usable public
API, and their request signing changes often enough that reimplementing it is a
standing maintenance cost. MediaCrawler solves that a different way: it drives a
real logged-in browser through Playwright, so there is nothing to sign.

It also ships its own FastAPI service (`api/`), so this collector talks to that
rather than to a wrapper written here. Three of its endpoints matter:

    POST /api/crawler/start        begin a run
    GET  /api/crawler/status       idle | running | stopping | error
    GET  /api/data/files           what has been written, newest first
    GET  /api/data/files/{path}    that file's rows

Two facts about that service shape this collector, and neither is optional:

* **It runs one crawl at a time.** `start` returns false while a process is
  alive. So feeds queue behind each other rather than running in parallel.
* **A crawl takes minutes.** Blocking `fetch` on it would hold a database
  transaction open for the duration, on every pass. So a pass never waits: it
  either starts a run and returns nothing, or harvests the run it started last
  time. `Feed.cursor` -- the collector-private resume point -- carries which of
  those it is. One feed therefore needs two passes per refresh, which is the
  right trade for a source measured in hours, not minutes.

Feed identifiers are `platform:type:argument`:

    xhs:search:AI 工具          小红书搜索
    dy:search:副业              抖音搜索
    bili:creator:123456         B站 UP 主
    zhihu:search:自动化         知乎搜索
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx

from ..models import Feed
from .base import Collector, EntryDraft, TransientFetchError

logger = logging.getLogger(__name__)

PLATFORMS = {
    "xhs": "小红书",
    "dy": "抖音",
    "ks": "快手",
    "bili": "B站",
    "wb": "微博",
    "tieba": "贴吧",
    "zhihu": "知乎",
}

# Exactly MediaCrawler's CrawlerTypeEnum. Anything else is rejected by its API
# with a 422 that would land in the feed's error box as a validation blob.
TYPES = {"search", "detail", "creator"}

# Per-platform field names for the same idea. MediaCrawler stores each platform
# in that platform's own vocabulary -- note_id / aweme_id / video_id /
# content_id -- so normalising means trying the ones that exist rather than
# writing seven near-identical adapters.
ID_KEYS = ("note_id", "aweme_id", "video_id", "content_id", "note_url", "id")
URL_KEYS = ("note_url", "aweme_url", "video_url", "content_url", "url")
BODY_KEYS = ("desc", "content_text", "content", "abstract")
TIME_KEYS = ("time", "create_time", "created_time", "publish_time", "created_at")
STAT_KEYS = {
    "liked_count": "赞",
    "collected_count": "收藏",
    "comment_count": "评论",
    "share_count": "分享",
    "video_play_count": "播放",
    "voteup_count": "赞同",
}

# One file holds a whole day of one platform's results, appended to across runs,
# so a harvest re-reads rows it has already seen. upsert_entries dedupes them;
# this only bounds how much is pulled over the wire.
HARVEST_LIMIT = 200


class MediaCrawlerCollector(Collector):
    kind = "mediacrawler"

    timeout = 60.0
    # Only the sidecar's own HTTP calls happen here, but starting seven feeds in
    # the same second just means six immediate refusals.
    pace_seconds = 5.0

    def __init__(self, base_url: str) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")

    # -- plumbing ---------------------------------------------------------
    def _client(self) -> httpx.Client:
        # The sidecar is a compose service on the internal network, so this
        # deliberately does not go through the egress proxy -- same rule as
        # base._is_internal applies to RSSHub.
        return httpx.Client(timeout=self.timeout, base_url=self.base_url)

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        if not self.base_url:
            raise ValueError(
                "没有配置 MediaCrawler 服务地址（设置 → 抓取 → MediaCrawler 服务地址）。"
                "国内平台没有公开 feed，必须靠这个边车带登录态去取。"
            )

        platform, crawler_type, argument = _parse(feed.external_id or "")

        with self._client() as client:
            try:
                status = client.get("/api/crawler/status").json()
            except httpx.HTTPError as exc:
                raise TransientFetchError(f"连接 MediaCrawler 边车失败：{exc}") from exc

            state = str(status.get("status") or "")

            if state in {"running", "stopping"}:
                busy = status.get("platform") or "另一个任务"
                raise TransientFetchError(f"MediaCrawler 正在跑 {busy}，下一轮再来")

            # A run we started has finished (or failed); collect whatever it
            # wrote before queueing anything new.
            if feed.cursor:
                started_at = feed.cursor
                feed.cursor = None
                if state == "error":
                    raise TransientFetchError(
                        f"上一轮抓取失败：{status.get('error_message') or '边车未说明原因'}"
                    )
                return self._harvest(client, platform, argument, started_at)

            self._start(client, feed, platform, crawler_type, argument)
            return []

    # -- the two halves ---------------------------------------------------
    def _start(
        self, client: httpx.Client, feed: Feed, platform: str, crawler_type: str, argument: str
    ) -> None:
        body = {
            "platform": platform,
            # cookie, not qrcode: nobody is watching this at 07:00 to scan one.
            # The cookies themselves live in the sidecar's own config, never in
            # InfoHub -- see ops/mediacrawler/README.md.
            "login_type": "cookie",
            "crawler_type": crawler_type,
            "start_page": 1,
            # Comments would multiply the run time and the pain-point scorer
            # reads the post, not the thread under it.
            "enable_comments": False,
            "enable_sub_comments": False,
            # json, not the default jsonl: the sidecar's own file listing only
            # recognises .json/.csv/.xlsx, so jsonl output would be written and
            # then be invisible to the endpoint that reads it back.
            "save_option": "json",
            "headless": True,
            "max_notes_count": 30,
        }
        if crawler_type == "search":
            body["keywords"] = argument
        elif crawler_type == "creator":
            body["creator_ids"] = argument
        else:
            body["specified_ids"] = argument

        resp = client.post("/api/crawler/start", json=body)
        if resp.status_code >= 500:
            raise TransientFetchError(f"MediaCrawler 边车返回 {resp.status_code}")
        if resp.status_code == 422:
            raise ValueError(f"边车拒绝了这个任务参数：{resp.text[:300]}")
        resp.raise_for_status()

        payload = resp.json()
        if payload.get("success") is False:
            raise TransientFetchError(f"边车没有接受任务：{payload.get('message') or '已有任务在跑'}")

        feed.cursor = datetime.now(timezone.utc).isoformat()
        logger.info("mediacrawler started feed=%s %s/%s", feed.id, platform, crawler_type)

    def _harvest(
        self, client: httpx.Client, platform: str, argument: str, started_at: str
    ) -> list[EntryDraft]:
        try:
            since = datetime.fromisoformat(started_at).timestamp()
        except ValueError:
            since = 0.0

        files = client.get(
            "/api/data/files", params={"platform": platform, "file_type": "json"}
        ).json()

        rows: list[dict] = []
        for info in files.get("files") or []:
            # Files are newest-first; anything untouched since the run started
            # belongs to an earlier one.
            if float(info.get("modified_at") or 0) < since - 60:
                break
            content = client.get(
                f"/api/data/files/{info['path']}",
                params={"preview": "true", "limit": HARVEST_LIMIT},
            ).json()
            data = content.get("data")
            if isinstance(data, list):
                rows.extend(row for row in data if isinstance(row, dict))

        if not rows:
            logger.info("mediacrawler harvest found nothing for %s", platform)
            return []

        # One file accumulates a whole day across every keyword crawled into it,
        # so rows from a different feed's search are in there too. MediaCrawler
        # stamps each row with the keyword that produced it, which separates
        # them exactly; platforms that do not stamp it fall through unfiltered.
        keyword = argument.strip()
        if keyword and any(row.get("source_keyword") for row in rows):
            rows = [r for r in rows if not r.get("source_keyword") or r["source_keyword"] == keyword]

        drafts: list[EntryDraft] = []
        for row in rows:
            draft = _to_draft(row, platform)
            if draft is not None:
                drafts.append(draft)
        logger.info("mediacrawler harvested %d rows for %s", len(drafts), platform)
        return drafts


def _first(row: dict, keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = row.get(key)
        if value not in (None, "", 0):
            return str(value)
    return None


def _to_draft(row: dict, platform: str) -> EntryDraft | None:
    external_id = _first(row, ID_KEYS)
    if not external_id:
        return None

    body = _first(row, BODY_KEYS) or ""
    title = str(row.get("title") or "").strip() or body[:80] or "(无标题)"
    url = _first(row, URL_KEYS)

    bits = [f"{label} {row[key]}" for key, label in STAT_KEYS.items() if row.get(key)]
    parts = []
    if body:
        parts.append(f"<div>{body}</div>")
    if bits:
        parts.append(f"<p><small>{' · '.join(bits)}</small></p>")
    if url:
        parts.append(f'<p><a href="{url}">在{PLATFORMS.get(platform, platform)}打开</a></p>')

    return EntryDraft(
        external_id=f"{platform}:{external_id}",
        title=title,
        url=url,
        author=row.get("nickname") or None,
        content_html="".join(parts) or None,
        content_text=body or None,
        published_at=_published(_first(row, TIME_KEYS)),
    )


def _published(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    try:
        number = float(value)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return datetime.now(timezone.utc)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

    # These platforms mix seconds and milliseconds even within one payload.
    # Anything past this threshold cannot be a plausible second count.
    if number > 1e11:
        number /= 1000
    try:
        return datetime.fromtimestamp(number, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return datetime.now(timezone.utc)


def _parse(external_id: str) -> tuple[str, str, str]:
    parts = [p.strip() for p in (external_id or "").split(":", 2)]
    if len(parts) < 2 or not parts[0]:
        raise ValueError(
            "国内平台源要写成 平台:类型:参数，例如 xhs:search:AI 工具。"
            f"可用平台：{'、'.join(PLATFORMS)}"
        )
    platform, crawler_type = parts[0].lower(), parts[1].lower()
    argument = parts[2] if len(parts) > 2 else ""
    if platform not in PLATFORMS:
        raise ValueError(f"不认识的平台 {platform!r}，可用：{'、'.join(PLATFORMS)}")
    if crawler_type not in TYPES:
        raise ValueError(f"不认识的类型 {crawler_type!r}，可用：{'、'.join(sorted(TYPES))}")
    if not argument:
        raise ValueError(f"{crawler_type} 类型必须带参数，例如 {platform}:{crawler_type}:关键词")
    return platform, crawler_type, argument
