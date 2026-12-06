"""热点工具选题：tool-scout 提出 → 运营日报里挑 → 本机定时生成。

数据流
  · 本机 tool-scout 每天 05:00 让 Claude（sonnet 5.5）从热榜里提 10 个选题，
    经 `docker exec -i infohub-api-1 python -m app.services.tool_topics ingest` 写进来；
    同时在「运营日报」分组里放一篇「热点工具选题 · 日期」，阅读器认出作者 ToolScout，换成选题看板。
  · 人在看板上点「选这个」（可附补充要求）→ status=selected。
  · 本机 tool-scout 每 30 分钟 `pending` 取选中的，`mark` 回写 building / published / failed。

为什么走 docker exec 而不是 HTTP：本机脚本和库在同一台机器，exec 进容器就有库连接，
不用给本机脚本发 InfoHub 登录凭据，也不用开新的对外接口。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, time, timezone
from html import escape
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Entry, Feed, FeedKind, Folder, ToolTopic
from . import tenancy

TZ = ZoneInfo("Asia/Shanghai")
SOURCE = "toolscout:topics"
FOLDER = "运营日报"
AUTHOR = "ToolScout"
STATUSES = ("proposed", "selected", "building", "published", "failed", "skipped")
SLUG = re.compile(r"^[a-z][a-z0-9-]{2,40}$")
SOURCE_LABEL = {"douyin": "抖音热榜", "xhs": "小红书热榜", "github": "GitHub Trending"}
PLACEMENT_LABEL = {"site": "网站工具", "both": "网站→配置台", "console": "配置台工具"}


def _clip(value, n: int) -> str:
    return value.strip()[:n] if isinstance(value, str) else ""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_feed(db: Session) -> Feed:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.pg_advisory_xact_lock(81008322)))
    feed = db.scalar(select(Feed).where(Feed.kind == FeedKind.push, Feed.external_id == SOURCE))
    if feed:
        # 多用户：内部源挂在主管理员名下，阅读器里才看得到（老库迁移时已经挂过，这里兜底）。
        tenancy.ensure_admin_subscription(db, feed, FOLDER)
        return feed
    admin = tenancy.primary_admin_id(db)
    if not db.scalar(select(Folder).where(Folder.name == FOLDER, Folder.owner_id == admin)):
        db.add(Folder(owner_id=admin, name=FOLDER, icon="📊", sort_order=0))
        db.flush()
    feed = Feed(kind=FeedKind.push, external_id=SOURCE, title="热点工具选题", folder=FOLDER,
                is_active=True, pain_scan=False, site_url=None)
    db.add(feed)
    db.flush()
    tenancy.ensure_admin_subscription(db, feed, FOLDER)
    return feed


def entry_external_id(day: date) -> str:
    return f"toolscout-topics:{day.isoformat()}"


def day_of_entry(entry: Entry) -> date | None:
    m = re.fullmatch(r"toolscout-topics:(\d{4}-\d{2}-\d{2})", entry.external_id or "")
    return date.fromisoformat(m.group(1)) if m else None


def _normalize_topic(raw: dict, rank: int) -> dict | None:
    slug = _clip(raw.get("slug"), 41)
    title = _clip(raw.get("title"), 60)
    if not SLUG.match(slug) or not title:
        return None
    return {**raw, "slug": slug, "title": title, "rank": rank}


def _render_entry(day: date, topics: list[dict], summary: dict) -> tuple[str, str]:
    """看板之外的兜底正文：搜索、导出和老客户端看到的就是这一份。"""
    parts = [f"<p>{escape(day.isoformat())} 的热点工具选题，共 {len(topics)} 个。"
             "在 InfoHub 阅读器里打开这一篇是选题看板：筛选、看详情、点「选这个」，选中的会在 30 分钟内自动开工。</p>"]
    if summary.get("note"):
        parts.append(f"<p>{escape(_clip(summary['note'], 400))}</p>")
    parts.append("<ol>")
    for t in topics:
        hot = t.get("hot") or {}
        src = SOURCE_LABEL.get(hot.get("source"), hot.get("source") or "")
        parts.append(f"<li><b>{escape(t['title'])}</b>：{escape(_clip(t.get('pitch'), 120))}"
                     f"（{escape(src)}「{escape(_clip(hot.get('title'), 60))}」）</li>")
    parts.append("</ol>")
    html = "".join(parts)
    return html, re.sub("<[^>]+>", " ", html)


def ingest(db: Session, data: dict) -> dict:
    day = date.fromisoformat(str(data["day"]))
    raw_topics = data.get("topics") or []
    if not isinstance(raw_topics, list) or not raw_topics or len(raw_topics) > 30:
        raise ValueError("topics 要是 1–30 条")
    feed = ensure_feed(db)
    topics, created, kept = [], 0, 0
    for i, raw in enumerate(raw_topics, start=1):
        t = _normalize_topic(raw if isinstance(raw, dict) else {}, i)
        if not t:
            continue
        topics.append(t)
        row = db.scalar(select(ToolTopic).where(ToolTopic.day == day, ToolTopic.slug == t["slug"]))
        if row is None:
            db.add(ToolTopic(day=day, slug=t["slug"], rank=i, title=t["title"],
                             payload_json=json.dumps(t, ensure_ascii=False), status="proposed"))
            created += 1
        else:
            # 已经有人动过（选中 / 在做 / 做完）就不覆盖方案，避免挑的和做的不是同一个东西。
            if row.status in ("proposed", "skipped"):
                row.rank, row.title, row.payload_json = i, t["title"], json.dumps(t, ensure_ascii=False)
            kept += 1
    if not topics:
        raise ValueError("没有一条合格的选题（slug / title）")
    html, text = _render_entry(day, topics, data.get("summary") or {})
    ext = entry_external_id(day)
    entry = db.scalar(select(Entry).where(Entry.feed_id == feed.id, Entry.external_id == ext))
    now = _now()
    if entry is None:
        entry = Entry(feed_id=feed.id, external_id=ext, title=f"热点工具选题 · {day.isoformat()}", author=AUTHOR,
                      content_html=html, content_text=text, summary=None,
                      published_at=datetime.combine(day, time(5, 0), TZ), translated_at=now)
        db.add(entry)
    else:
        entry.content_html, entry.content_text = html, text
    feed.last_fetched_at, feed.last_error = now, None
    db.flush()
    return {"day": day.isoformat(), "entry_id": entry.id, "created": created, "kept": kept}


def topic_view(row: ToolTopic) -> dict:
    try:
        payload = json.loads(row.payload_json or "{}")
    except ValueError:
        payload = {}
    try:
        result = json.loads(row.result_json) if row.result_json else None
    except ValueError:
        result = None
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    return {"id": row.id, "day": row.day.isoformat(), "slug": row.slug, "rank": row.rank, "title": row.title,
            "status": row.status, "note": row.note or "", "plan": payload, "result": result, "error": row.error or "",
            "selected_at": iso(row.selected_at), "started_at": iso(row.started_at), "finished_at": iso(row.finished_at)}


def board(db: Session, day: date | None = None) -> dict:
    days = [d for (d,) in db.execute(select(ToolTopic.day).group_by(ToolTopic.day).order_by(ToolTopic.day.desc()).limit(30))]
    day = day or (days[0] if days else datetime.now(TZ).date())
    rows = db.scalars(select(ToolTopic).where(ToolTopic.day == day).order_by(ToolTopic.rank, ToolTopic.id)).all()
    counts = {s: 0 for s in STATUSES}
    for r in rows:
        counts[r.status] = counts.get(r.status, 0) + 1
    # 别的日子里还在排队 / 在做的，也要让人看见（昨天选的今天还没做完）。
    queue = db.scalars(select(ToolTopic).where(ToolTopic.status.in_(("selected", "building")), ToolTopic.day != day)
                       .order_by(ToolTopic.selected_at)).all()
    return {"day": day.isoformat(), "days": [d.isoformat() for d in days], "counts": counts,
            "topics": [topic_view(r) for r in rows], "queue": [topic_view(r) for r in queue],
            "schedule": "选中后由本机每 30 分钟取一次开工，一个工具大约 10–20 分钟做完，自动上架到 dbuddy工作台。"}


TRANSITIONS = {
    "select": ({"proposed", "skipped", "failed"}, "selected"),
    "unselect": ({"selected"}, "proposed"),
    "skip": ({"proposed"}, "skipped"),
    "retry": ({"failed"}, "selected"),
}


def act(db: Session, topic_id: int, action: str, note: str | None = None) -> dict:
    row = db.get(ToolTopic, topic_id)
    if row is None:
        raise LookupError("没有这个选题")
    allowed, target = TRANSITIONS[action]
    if row.status not in allowed:
        raise ValueError(f"现在是「{row.status}」，不能{ {'select': '选择', 'unselect': '撤回', 'skip': '跳过', 'retry': '重做'}[action] }")
    row.status = target
    if target == "selected":
        row.selected_at, row.error = _now(), None
        if note is not None:
            row.note = _clip(note, 1000) or None
    db.flush()
    return topic_view(row)


# ---------------------------------------------------------------- 本机脚本用的命令
def pending(db: Session, limit: int = 3) -> list[dict]:
    rows = db.scalars(select(ToolTopic).where(ToolTopic.status == "selected").order_by(ToolTopic.selected_at).limit(limit)).all()
    return [topic_view(r) for r in rows]


def mark(db: Session, topic_id: int, status: str, data: dict) -> dict:
    if status not in ("building", "published", "failed", "selected"):
        raise ValueError("mark 只收 building / published / failed / selected")
    row = db.get(ToolTopic, topic_id)
    if row is None:
        raise LookupError("没有这个选题")
    row.status = status
    if status == "building":
        row.started_at, row.error = _now(), None
    elif status in ("published", "failed"):
        row.finished_at = _now()
        if status == "published":
            row.result_json, row.error = json.dumps(data.get("result") or {}, ensure_ascii=False), None
        else:
            row.error = _clip(str(data.get("error") or "生成失败"), 2000)
    db.flush()
    return topic_view(row)


def _cli(argv: list[str]) -> int:
    from ..db import SessionLocal, engine
    from ..models import Base

    Base.metadata.create_all(engine, tables=[ToolTopic.__table__])
    cmd = argv[0] if argv else ""
    body = json.loads(sys.stdin.read() or "{}") if cmd in ("ingest", "mark") else {}
    with SessionLocal() as db:
        if cmd == "ingest":
            out = ingest(db, body)
        elif cmd == "pending":
            out = pending(db, int(argv[1]) if len(argv) > 1 else 3)
        elif cmd == "mark":
            out = mark(db, int(argv[1]), argv[2], body)
        elif cmd == "board":
            out = board(db, date.fromisoformat(argv[1]) if len(argv) > 1 else None)
        elif cmd == "select":  # 测试 / 手工补救用：等同于看板上点「选这个」
            out = act(db, int(argv[1]), "select", argv[2] if len(argv) > 2 else None)
        else:
            print("用法: python -m app.services.tool_topics ingest|pending [n]|mark <id> <status>|board [day]|select <id> [note]", file=sys.stderr)
            return 2
        db.commit()
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(_cli(sys.argv[1:]))
    except (ValueError, LookupError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)
