"""文件夹级 AI 每日日报服务（2026-12-06）。

每个用户可以在任意分组的「…」菜单开启每日 AI 日报，也可以随时手动一键生成。
直接复用 InfoHub 的 llm.chat（已登记的 AI 供应商和默认/日报模型），无需额外宿主机脚本。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import session_scope
from ..models import Entry, Feed, FeedSubscription, Folder, FolderDigest
from . import llm, reports, runtime_settings, tenancy
from .webpages import effective_content

logger = logging.getLogger(__name__)

MAX_ENTRIES = 60
EXCERPT_CHARS = 420
_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")

SYSTEM_PROMPT = """你是用户的专属情报分析师。你会收到某个信息分组（文件夹）内最近抓到的文章列表（JSON）。
请为这个分组撰写一份清晰、有洞察的「AI 每日日报」，帮助用户在 1 分钟内掌握这个分组最重要的进展。

只输出合法的 JSON 对象，不要包含额外解释，结构如下：
{
  "headline": "一句话概括今天这个分组最重要的事（不超过 32 字，具体有力，不说空话）",
  "overview": "3-5 句连贯的简体中文，说清这个分组今天的整体动向、亮点与值得关注的变化",
  "highlights": [
    {
      "entry_id": 123,
      "title": "精炼可读的中文标题",
      "source": "来源名称",
      "url": "原文链接或 null",
      "summary": "1-2 句说明核心信息增量与为什么值得读"
    }
  ],
  "trends": ["2-4 条值得留意的趋势、共性或信号"],
  "takeaways": ["1-3 条对读者有帮助的启发或可跟进线索"]
}

要求：
- highlights 挑选最值得看的 3-10 条（若总文章数少于 3 条则全选），按重要性排序；重复事件合并。
- entry_id 必须严格来自输入 JSON 中的 id（整数）。
- 全部用简体中文，专有名词、产品名、代码标识符保留原文。"""


def _excerpt(entry: Entry) -> str:
    _, body = effective_content(entry)
    text = entry.summary or entry.translation or body or ""
    text = _WS.sub(" ", _TAGS.sub(" ", text)).strip()
    return text[:EXCERPT_CHARS]


def collect_folder_entries(
    db: Session,
    uid: int,
    folder_name: str,
    day: date,
    tz: ZoneInfo,
    *,
    limit: int = MAX_ENTRIES,
) -> tuple[list[tuple[Entry, Feed, FeedSubscription]], str]:
    """收集某个分组在指定日期的文章。如果是「今天」且当天条数太少，顺滑回溯最近 24h/72h，避免早上刚点生成就空着。"""
    base = (
        select(Entry, Feed, FeedSubscription)
        .join(Feed, Feed.id == Entry.feed_id)
        .join(FeedSubscription, tenancy.sub_join(uid))
        .where(FeedSubscription.folder == folder_name)
    )
    start, end = reports.day_bounds(day, tz)
    rows = list(
        db.execute(
            base.where(Entry.published_at >= start, Entry.published_at < end)
            .order_by(Entry.published_at.desc(), Entry.id.desc())
            .limit(limit)
        ).all()
    )
    if rows:
        return rows, day.isoformat()

    today = reports.today_in(tz)
    if day == today:
        now_utc = datetime.now(timezone.utc)
        for hours, label in ((24, "最近 24 小时"), (72, "最近 3 天"), (168, "最近 7 天")):
            rows = list(
                db.execute(
                    base.where(Entry.published_at >= now_utc - timedelta(hours=hours))
                    .order_by(Entry.published_at.desc(), Entry.id.desc())
                    .limit(limit)
                ).all()
            )
            if rows:
                return rows, label
    return [], day.isoformat()


def _normalize_payload(raw: Any, items_by_id: dict[int, dict[str, Any]], folder_name: str, day: date, window_label: str) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    headline = str(data.get("headline") or "").strip()[:280] or f"「{folder_name}」{day.isoformat()} 日报"
    overview = str(data.get("overview") or "").strip()

    highlights: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for item in data.get("highlights") or []:
        if not isinstance(item, dict):
            continue
        eid = item.get("entry_id")
        try:
            eid = int(eid) if eid is not None else None
        except (TypeError, ValueError):
            eid = None
        src_item = items_by_id.get(eid) if eid is not None else None
        if eid is not None and eid not in items_by_id:
            eid = None
        if eid is not None:
            if eid in seen_ids:
                continue
            seen_ids.add(eid)
        title = str(item.get("title") or (src_item["title"] if src_item else "")).strip()
        if not title:
            continue
        highlights.append({
            "entry_id": eid,
            "title": title,
            "source": str(item.get("source") or (src_item["source"] if src_item else "")).strip(),
            "url": item.get("url") or (src_item["url"] if src_item else None),
            "summary": str(item.get("summary") or "").strip(),
        })

    trends = [str(x).strip() for x in (data.get("trends") or []) if str(x).strip()][:8]
    takeaways = [str(x).strip() for x in (data.get("takeaways") or []) if str(x).strip()][:6]

    return {
        "folder": folder_name,
        "date": day.isoformat(),
        "window": window_label,
        "headline": headline,
        "overview": overview,
        "highlights": highlights,
        "trends": trends,
        "takeaways": takeaways,
    }


def _model_key(conf: dict) -> str:
    if str(conf.get("model_infohub_report") or "").strip():
        return "model_infohub_report"
    return "ai_model"


def generate_digest_sync(digest_id: int) -> None:
    """真正执行一次文件夹日报生成（在 FastAPI BackgroundTasks 或 worker 里跑）。"""
    with session_scope() as db:
        digest = db.get(FolderDigest, digest_id)
        if digest is None:
            return
        folder = db.get(Folder, digest.folder_id)
        if folder is None:
            digest.status = "failed"
            digest.error = "分组已不存在"
            return
        conf = runtime_settings.load(db, fresh=True)
        tz = reports.get_tz(str(conf.get("report_timezone") or ""))
        rows, window_label = collect_folder_entries(db, digest.user_id, folder.name, digest.digest_date, tz)
        digest.entry_count = len(rows)
        folder_name = folder.name
        day = digest.digest_date
        owner_id = digest.user_id

        if not rows:
            digest.status = "failed"
            digest.error = f"分组「{folder_name}」在 {window_label} 内没有抓到文章，暂时无法生成日报"
            return

        corpus_items = []
        items_by_id: dict[int, dict[str, Any]] = {}
        for entry, feed, sub in rows:
            item = {
                "id": entry.id,
                "title": entry.title_translated or entry.title,
                "source": (sub.title if sub and sub.title else feed.title),
                "url": entry.url,
                "published_at": entry.published_at.astimezone(tz).strftime("%Y-%m-%d %H:%M"),
                "excerpt": _excerpt(entry),
            }
            corpus_items.append(item)
            items_by_id[entry.id] = item

        key = _model_key(conf)
        spec = llm.spec_for(conf, key)
        digest.status = "running"
        digest.model = spec or None
        digest.error = None

    prompt = json.dumps(
        {
            "folder": folder_name,
            "date": day.isoformat(),
            "window": window_label,
            "total_entries": len(corpus_items),
            "entries": corpus_items,
        },
        ensure_ascii=False,
    )

    payload_dict: dict[str, Any] | None = None
    error: str | None = None
    try:
        raw_text = llm.chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            conf,
            model_key=key,
            purpose="folder_digest",
            owner_id=owner_id,
            temperature=0.25,
            timeout=180.0,
        )
        try:
            parsed = llm.parse_json(raw_text)
        except llm.LLMUnavailable:
            parsed = {"headline": f"「{folder_name}」{day.isoformat()} 日报", "overview": raw_text.strip(), "highlights": []}
        payload_dict = _normalize_payload(parsed, items_by_id, folder_name, day, window_label)
    except Exception as exc:  # noqa: BLE001
        logger.warning("folder digest %s (%s) failed: %s", digest_id, folder_name, exc)
        error = str(exc)[:1000]

    with session_scope() as db:
        digest = db.get(FolderDigest, digest_id)
        if digest is None:
            return
        if payload_dict is not None:
            digest.status = "ready"
            digest.headline = payload_dict["headline"]
            digest.summary = payload_dict["overview"]
            digest.payload = json.dumps(payload_dict, ensure_ascii=False)
            digest.error = None
            digest.generated_at = datetime.now(timezone.utc)
        else:
            digest.status = "failed"
            digest.error = error or "生成失败"


def scheduled_pass() -> int:
    """定时任务（由 worker 调用）：为开启了 daily_digest_enabled 且到达钟点的分组生成今日日报。"""
    due_ids: list[int] = []
    with session_scope() as db:
        conf = runtime_settings.load(db, fresh=True)
        tz = reports.get_tz(str(conf.get("report_timezone") or ""))
        now_local = datetime.now(tz)
        today = now_local.date()

        if not llm.available(conf, _model_key(conf), db=db):
            return 0

        folders = list(
            db.execute(
                select(Folder).where(Folder.daily_digest_enabled.is_(True)).order_by(Folder.id)
            ).scalars()
        )
        for folder in folders:
            if folder.owner_id is None:
                continue
            target_hour = folder.daily_digest_hour if folder.daily_digest_hour is not None else 8
            if now_local.hour < target_hour:
                continue
            existing = db.scalar(
                select(FolderDigest.id).where(
                    FolderDigest.folder_id == folder.id,
                    FolderDigest.digest_date == today,
                )
            )
            if existing is not None:
                continue
            rows, _ = collect_folder_entries(db, folder.owner_id, folder.name, today, tz, limit=1)
            if not rows:
                continue
            row = FolderDigest(
                user_id=folder.owner_id,
                folder_id=folder.id,
                digest_date=today,
                status="running",
            )
            db.add(row)
            db.flush()
            due_ids.append(row.id)

    for digest_id in due_ids:
        generate_digest_sync(digest_id)
    return len(due_ids)
