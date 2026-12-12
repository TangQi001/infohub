"""修改验收：自动修复流程每发一个版本，在「运营日报」里放一篇修改报告，主人逐个 issue 看效果、点验收。

数据流
  · 自动修复流程（本机 Orca 定时任务）发版且部署成功后，经
    `docker exec -i infohub-api-1 python -m app.services.change_reports ingest` 写进来（JSON 从 stdin 读）：
    一个版本一篇「修改报告 · vX.Y.Z」（作者 AutoFix，阅读器认出后换成验收看板），每个 issue 一行 ChangeReview。
  · 主人在看板上点「验收」或「打回」（打回要写意见）。
  · 自动修复流程每轮开始 `decisions` 取还没同步的结论：验收的去 GitHub 关 issue，打回的按意见返工；
    处理完 `synced <id>` 回写。

和工具选题（tool_topics）一样走 docker exec：流程和库在同一台机器，不用给它发 InfoHub 凭据。
同样的事也能走 HTTP（api/change_reports.py），插件对外开放后用 API 令牌调。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from html import escape

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import ChangeReview, Entry, Feed, FeedKind, Folder
from . import tenancy

SOURCE = "autofix:changes"
FOLDER = "运营日报"
AUTHOR = "AutoFix"
STATUSES = ("pending", "accepted", "rejected", "superseded")
RELEASE = re.compile(r"^v\d+\.\d+\.\d+$")
FIELDS = {"summary": 2000, "understanding": 1000, "verify": 1000, "verify_url": 500, "url": 300, "commit": 60}


def _clip(value, n: int) -> str:
    return value.strip()[:n] if isinstance(value, str) else ""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_feed(db: Session) -> Feed:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.pg_advisory_xact_lock(81008323)))
    feed = db.scalar(select(Feed).where(Feed.kind == FeedKind.push, Feed.external_id == SOURCE))
    if feed:
        tenancy.ensure_admin_subscription(db, feed, FOLDER)
        return feed
    admin = tenancy.primary_admin_id(db)
    if not db.scalar(select(Folder).where(Folder.name == FOLDER, Folder.owner_id == admin)):
        db.add(Folder(owner_id=admin, name=FOLDER, icon="📊", sort_order=0))
        db.flush()
    feed = Feed(kind=FeedKind.push, external_id=SOURCE, title="自动修复 · 修改报告", folder=FOLDER,
                is_active=True, pain_scan=False, site_url=None)
    db.add(feed)
    db.flush()
    tenancy.ensure_admin_subscription(db, feed, FOLDER)
    return feed


def entry_external_id(release: str) -> str:
    return f"autofix:{release}"


def release_of_entry(entry: Entry | None) -> str | None:
    m = re.fullmatch(r"autofix:(v\d+\.\d+\.\d+)", (entry.external_id if entry else "") or "")
    return m.group(1) if m else None


def _normalize_item(raw: dict) -> dict | None:
    try:
        issue = int(raw.get("issue"))
    except (TypeError, ValueError):
        return None
    title = _clip(raw.get("title"), 200)
    if issue <= 0 or not title:
        return None
    return {"issue": issue, "title": title, **{k: _clip(raw.get(k), n) for k, n in FIELDS.items()}}


def _render_entry(release: str, items: list[dict], data: dict) -> tuple[str, str]:
    """看板之外的兜底正文：搜索、导出和老客户端看到的就是这一份。"""
    parts = [f"<p>{escape(release)} 修了 {len(items)} 个 issue，已自动部署。"
             "在 InfoHub 阅读器里打开这一篇是验收看板：看效果，逐个点「验收」或「打回」。</p>"]
    if data.get("note"):
        parts.append(f"<p>{escape(_clip(data['note'], 600))}</p>")
    parts.append("<ol>")
    for it in items:
        parts.append(f"<li><b>#{it['issue']} {escape(it['title'])}</b>：{escape(it['summary'])}"
                     + (f"<br>去哪看：{escape(it['verify'])}" if it["verify"] else "") + "</li>")
    parts.append("</ol>")
    html = "".join(parts)
    return html, re.sub("<[^>]+>", " ", html)


def ingest(db: Session, data: dict) -> dict:
    release = _clip(data.get("release"), 40)
    if not RELEASE.match(release):
        raise ValueError("release 要是 vX.Y.Z")
    raw_items = data.get("items") or []
    if not isinstance(raw_items, list) or not raw_items or len(raw_items) > 50:
        raise ValueError("items 要是 1–50 条")
    items = [it for it in (_normalize_item(r if isinstance(r, dict) else {}) for r in raw_items) if it]
    if not items:
        raise ValueError("没有一条合格的修改（issue / title）")
    feed = ensure_feed(db)
    created = 0
    for it in items:
        # 同一个 issue 在新版本里又改了：旧版本里还没验收的那条作废，只验最新的。
        for old in db.scalars(select(ChangeReview).where(ChangeReview.issue == it["issue"], ChangeReview.release != release,
                                                         ChangeReview.status == "pending")):
            old.status = "superseded"
        row = db.scalar(select(ChangeReview).where(ChangeReview.release == release, ChangeReview.issue == it["issue"]))
        payload = json.dumps(it, ensure_ascii=False)
        if row is None:
            db.add(ChangeReview(release=release, issue=it["issue"], title=it["title"], payload_json=payload))
            created += 1
        else:
            row.title, row.payload_json = it["title"], payload
    html, text = _render_entry(release, items, data)
    ext = entry_external_id(release)
    entry = db.scalar(select(Entry).where(Entry.feed_id == feed.id, Entry.external_id == ext))
    now = _now()
    if entry is None:
        entry = Entry(feed_id=feed.id, external_id=ext, title=f"修改报告 · {release}", author=AUTHOR,
                      url=_clip(data.get("url"), 500) or None, content_html=html, content_text=text, summary=None,
                      published_at=now, translated_at=now)
        db.add(entry)
    else:
        entry.content_html, entry.content_text = html, text
    feed.last_fetched_at, feed.last_error = now, None
    db.flush()
    return {"release": release, "entry_id": entry.id, "created": created, "items": len(items)}


def review_view(row: ChangeReview) -> dict:
    try:
        payload = json.loads(row.payload_json or "{}")
    except ValueError:
        payload = {}
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    return {"id": row.id, "release": row.release, "issue": row.issue, "title": row.title, "status": row.status,
            "note": row.note or "", "summary": payload.get("summary", ""), "understanding": payload.get("understanding", ""),
            "verify": payload.get("verify", ""), "verify_url": payload.get("verify_url", ""), "url": payload.get("url", ""),
            "commit": payload.get("commit", ""), "decided_at": iso(row.decided_at), "synced_at": iso(row.synced_at),
            "created_at": iso(row.created_at)}


def board(db: Session, release: str | None = None) -> dict:
    releases = [r for (r,) in db.execute(select(ChangeReview.release).group_by(ChangeReview.release)
                                         .order_by(func.max(ChangeReview.id).desc()).limit(30))]
    release = release or (releases[0] if releases else "")
    rows = db.scalars(select(ChangeReview).where(ChangeReview.release == release).order_by(ChangeReview.issue)).all()
    counts = {s: 0 for s in STATUSES}
    for r in rows:
        counts[r.status] = counts.get(r.status, 0) + 1
    # 别的版本里还没验收的，也放出来：一次看完所有待验收。
    queue = db.scalars(select(ChangeReview).where(ChangeReview.status == "pending", ChangeReview.release != release)
                       .order_by(ChangeReview.id)).all()
    return {"release": release, "releases": releases, "counts": counts,
            "items": [review_view(r) for r in rows], "queue": [review_view(r) for r in queue],
            "flow": "验收后，自动修复流程下一轮（每小时）会去 GitHub 关掉这个 issue；打回的按你的意见返工，修好后发新版本，这里会出现新的修改报告。"}


TRANSITIONS = {
    "accept": ({"pending", "rejected"}, "accepted"),
    "reject": ({"pending", "accepted"}, "rejected"),
    "undo": ({"accepted", "rejected"}, "pending"),
}


def act(db: Session, review_id: int, action: str, note: str | None = None) -> dict:
    row = db.get(ChangeReview, review_id)
    if row is None:
        raise LookupError("没有这条修改")
    allowed, target = TRANSITIONS[action]
    if row.status not in allowed:
        raise ValueError(f"现在是「{row.status}」，不能这样操作")
    if row.synced_at is not None:
        raise ValueError("结论已经同步到 GitHub，不能再改；有新问题请在 issue 里说明或提新 issue")
    if action == "reject":
        note = _clip(note, 2000)
        if not note:
            raise ValueError("打回要写一句哪里不对")
        row.note = note
    elif action == "accept":
        row.note = _clip(note, 2000) or None
    else:
        row.note = None
    row.status = target
    row.decided_at = _now() if target != "pending" else None
    db.flush()
    return review_view(row)


# ---------------------------------------------------------------- 自动修复流程用的命令
def decisions(db: Session) -> list[dict]:
    """已验收 / 已打回、还没同步回 GitHub 的。"""
    rows = db.scalars(select(ChangeReview).where(ChangeReview.status.in_(("accepted", "rejected")),
                                                 ChangeReview.synced_at.is_(None)).order_by(ChangeReview.decided_at)).all()
    return [review_view(r) for r in rows]


def pending(db: Session) -> list[dict]:
    rows = db.scalars(select(ChangeReview).where(ChangeReview.status == "pending").order_by(ChangeReview.id)).all()
    return [review_view(r) for r in rows]


def mark_synced(db: Session, review_id: int) -> dict:
    row = db.get(ChangeReview, review_id)
    if row is None:
        raise LookupError("没有这条修改")
    if row.status not in ("accepted", "rejected"):
        raise ValueError("只有已验收 / 已打回的才需要同步")
    row.synced_at = _now()
    db.flush()
    return review_view(row)


def _cli(argv: list[str]) -> int:
    from ..db import SessionLocal, engine
    from ..models import Base

    Base.metadata.create_all(engine, tables=[ChangeReview.__table__])
    cmd = argv[0] if argv else ""
    body = json.loads(sys.stdin.read() or "{}") if cmd == "ingest" else {}
    with SessionLocal() as db:
        if cmd == "ingest":
            out = ingest(db, body)
        elif cmd == "decisions":
            out = decisions(db)
        elif cmd == "pending":
            out = pending(db)
        elif cmd == "synced":
            out = mark_synced(db, int(argv[1]))
        elif cmd == "board":
            out = board(db, argv[1] if len(argv) > 1 else None)
        else:
            print("用法: python -m app.services.change_reports ingest|decisions|pending|synced <id>|board [release]", file=sys.stderr)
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
