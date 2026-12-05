"""OPML 导入 / 导出（2026-12-05）。

导入：每个带 xmlUrl 的 outline 是一个 RSS 源，外面那层不带 xmlUrl 的 outline 是分组（tenancy.ensure_folder）。
不逐个去抓：源建好、订上，首次抓取交给后台。到了套餐的订阅上限就停，剩下的记成跳过。
导出：只有 rss 源能写成 xmlUrl；网页、X、Reddit 这类写进一段注释，免得悄悄丢了。

解析不用第三方库：先拒掉 DOCTYPE / ENTITY（实体膨胀、外部实体都靠它们），再交给 xml.etree。
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Feed, FeedKind, FeedSubscription, Folder
from . import billing, tenancy
from .webpages import PageFetchError
from .webpages.network import validate_url

MAX_BYTES = 2 * 1024 * 1024
MAX_FEEDS = 2000
_DOCTYPE = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


class OpmlError(ValueError):
    pass


@dataclass
class Outline:
    url: str
    title: str
    site_url: str | None
    folder: str | None


def _text(node: ET.Element) -> str:
    return (node.get("title") or node.get("text") or "").strip()


def parse(data: bytes | str) -> list[Outline]:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if len(raw) > MAX_BYTES:
        raise OpmlError("OPML 文件超过 2 MB")
    if _DOCTYPE.search(raw):
        raise OpmlError("OPML 文件不能包含 DOCTYPE 或实体声明")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise OpmlError(f"不是有效的 OPML 文件（{exc}）") from exc
    if root.tag.lower() != "opml":
        raise OpmlError("不是有效的 OPML 文件（根节点不是 <opml>）")
    body = root.find("body")
    if body is None:
        raise OpmlError("OPML 文件里没有 <body>")

    out: list[Outline] = []

    def walk(node: ET.Element, folder: str | None) -> None:
        for child in node:
            if child.tag != "outline":
                continue
            url = (child.get("xmlUrl") or child.get("xmlurl") or "").strip()
            if url:
                own = folder
                if own is None and child.get("category"):
                    # 有的阅读器不嵌套，用 category="/科技/AI" 表示分组：取最后一段。
                    own = child.get("category", "").strip("/").split("/")[-1].split(",")[0].strip() or None
                out.append(Outline(url=url, title=_text(child)[:300], site_url=(child.get("htmlUrl") or "").strip()[:1000] or None,
                                   folder=own[:120] if own else None))
            else:
                # 分组可以嵌套；分组是平的，用最近的那一层的名字。
                walk(child, (_text(child) or folder or "")[:120] or None)

    walk(body, None)
    return out[:MAX_FEEDS]


def import_opml(db: Session, uid: int, data: bytes | str) -> dict:
    """返回 {added, existing, skipped:[{url, reason}], failed, limit_reached, total, feed_ids}。不 commit。

    feed_ids：这次订上、还没抓过的源，给接口排首次抓取。"""
    outlines = parse(data)
    added = existing = failed = 0
    skipped: list[dict] = []
    feed_ids: list[int] = []
    limit_reached = False
    seen: set[str] = set()
    for item in outlines:
        try:
            url = validate_url(item.url, resolve=False)
        except PageFetchError as exc:
            skipped.append({"url": item.url, "reason": str(exc)})
            continue
        if url in seen:
            continue
        seen.add(url)
        if limit_reached:
            skipped.append({"url": url, "reason": "已到订阅上限"})
            continue
        try:
            feed = db.scalar(select(Feed).where(Feed.kind == FeedKind.rss, Feed.external_id == url).limit(1))
            if feed is not None and tenancy.get_sub(db, uid, feed.id) is not None:
                existing += 1
                continue
            try:
                billing.check_can_add_feed(db, uid, FeedKind.rss)
            except HTTPException as exc:
                if exc.status_code == 422:
                    limit_reached = True
                    skipped.append({"url": url, "reason": str(exc.detail)})
                    continue
                skipped.append({"url": url, "reason": str(exc.detail)})
                continue
            if feed is None:
                feed = Feed(kind=FeedKind.rss, external_id=url, title=item.title or url[:300], site_url=item.site_url)
                try:
                    with db.begin_nested():
                        db.add(feed)
                        db.flush()
                except IntegrityError:
                    feed = db.scalar(select(Feed).where(Feed.kind == FeedKind.rss, Feed.external_id == url).limit(1))
                    if feed is None:
                        raise
            with db.begin_nested():
                tenancy.subscribe(db, uid, feed, folder=item.folder)
            added += 1
            if feed.last_fetched_at is None:
                feed_ids.append(feed.id)
        except Exception as exc:  # noqa: BLE001 — 一条坏了不影响整份文件
            failed += 1
            skipped.append({"url": url, "reason": f"导入失败（{type(exc).__name__}）"})
    return {"added": added, "existing": existing, "skipped": skipped, "failed": failed,
            "limit_reached": limit_reached, "total": len(outlines), "feed_ids": feed_ids}


# ------------------------------------------------------------------ export
def _comment_safe(text: str) -> str:
    return re.sub(r"-{2,}", "-", text).strip("-")


def export_opml(db: Session, uid: int, owner: str = "") -> bytes:
    rows = db.execute(
        select(Feed, FeedSubscription).join(FeedSubscription, tenancy.sub_join(uid))
        .where(Feed.external_id != "__seeded__")
        .order_by(FeedSubscription.folder, FeedSubscription.sort_order, Feed.title)
    ).all()
    order = {f.name: (f.sort_order, f.id) for f in db.scalars(select(Folder).where(Folder.owner_id == uid))}

    root = ET.Element("opml", version="2.0")
    head = ET.SubElement(root, "head")
    ET.SubElement(head, "title").text = f"InfoHub 订阅{' · ' + owner if owner else ''}"
    ET.SubElement(head, "dateCreated").text = format_datetime(datetime.now(timezone.utc))
    body = ET.SubElement(root, "body")

    groups: dict[str | None, list[tuple[Feed, FeedSubscription]]] = {}
    others: list[str] = []
    for feed, sub in rows:
        if feed.kind is not FeedKind.rss:
            others.append(f"{feed.kind.value}: {sub.title or feed.title} ({feed.external_id})")
            continue
        groups.setdefault(sub.folder or None, []).append((feed, sub))

    def outline(parent: ET.Element, feed: Feed, sub: FeedSubscription) -> None:
        title = sub.title or feed.title or feed.external_id
        attrs = {"type": "rss", "text": title, "title": title, "xmlUrl": feed.external_id}
        if feed.site_url:
            attrs["htmlUrl"] = feed.site_url
        ET.SubElement(parent, "outline", attrs)

    named = sorted((k for k in groups if k), key=lambda k: order.get(k, (10**9, 0)))
    for name in named:
        folder = ET.SubElement(body, "outline", {"text": name, "title": name})
        for feed, sub in groups[name]:
            outline(folder, feed, sub)
    for feed, sub in groups.get(None, []):
        outline(body, feed, sub)
    if others:
        body.append(ET.Comment(" 以下订阅源不是 RSS，OPML 里放不下，仅作记录：\n"
                               + "\n".join(_comment_safe(o) for o in others) + "\n"))

    ET.indent(root)
    buf = io.BytesIO()
    ET.ElementTree(root).write(buf, encoding="utf-8", xml_declaration=True)
    return buf.getvalue()
