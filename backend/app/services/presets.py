"""Feed presets: a named bundle of feeds added in one go.

A preset is a JSON file in app/presets/. The sidebar and the bulk-add script
can install a named bundle, after which the feeds are ordinary subscriptions.

Re-applying a preset is safe. A feed that already exists (same kind and
external_id) is left exactly as it is, so edits made since are kept.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Feed, FeedKind

PRESET_DIR = Path(__file__).resolve().parent.parent / "presets"


def available() -> list[dict[str, Any]]:
    out = []
    for path in sorted(PRESET_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        feeds = data.get("feeds") or []
        out.append({
            "name": path.stem,
            "title": data.get("title") or path.stem,
            "description": data.get("description") or "",
            "icon": data.get("icon") or "",
            "folder": data.get("folder") or "",
            "count": len(feeds),
            # 卡片上列几个代表源的名字。
            "sample": [str(f.get("title") or f.get("external_id")) for f in feeds[:4]],
            "_order": data.get("order", 999),
        })
    out.sort(key=lambda p: (p.pop("_order"), p["name"]))
    return out


def load(name: str) -> dict[str, Any]:
    path = PRESET_DIR / f"{name}.json"
    # The name comes from a URL; only files that are actually in the directory.
    if path.parent != PRESET_DIR or not path.is_file():
        raise KeyError(name)
    return json.loads(path.read_text(encoding="utf-8"))


def apply(db: Session, name: str, uid: int | None = None, *, privileged: bool = True) -> dict[str, Any]:
    """Add the preset's feeds that are missing from uid's subscriptions. Returns counts.

    多用户后源全站共享：已有的源直接订上，没有才新建。uid 不给 = 主管理员（命令行脚本）。
    privileged=False（免费用户）时不打开痛点扫描；超出套餐来源类型 / 数量的跳过。
    返回 added / skipped（已订或套餐外）/ limit_reached（到了订阅上限）/ feed_ids（这次订上的源，给首次抓取用）。
    """
    from fastapi import HTTPException

    from . import billing, tenancy

    preset = load(name)
    folder = (preset.get("folder") or "").strip() or None
    pain_scan = bool(preset.get("pain_scan"))
    if uid is None:
        uid = tenancy.primary_admin_id(db)
    if uid is None:
        raise RuntimeError("no admin user to own the preset feeds")
    if folder:
        tenancy.ensure_folder(db, uid, folder)

    added = skipped = 0
    limit_reached = False
    feed_ids: list[int] = []
    for spec in preset.get("feeds") or []:
        kind = FeedKind(spec["kind"])
        external_id = str(spec["external_id"]).strip()
        feed = db.scalar(select(Feed).where(Feed.kind == kind, Feed.external_id == external_id).limit(1))
        if feed is not None and tenancy.get_sub(db, uid, feed.id) is not None:
            skipped += 1
            continue
        try:
            billing.check_can_add_feed(db, uid, kind)
        except HTTPException as exc:  # 套餐外的直接跳过，不让整包失败
            skipped += 1
            limit_reached = limit_reached or exc.status_code == 422
            continue
        if feed is None:
            feed = Feed(kind=kind, external_id=external_id, title=spec.get("title") or external_id)
            db.add(feed)
            db.flush()
        tenancy.subscribe(db, uid, feed, folder=folder,
                          pain_scan=privileged and bool(spec.get("pain_scan", pain_scan)))
        added += 1
        feed_ids.append(feed.id)
    db.flush()
    return {"added": added, "skipped": skipped, "limit_reached": limit_reached, "feed_ids": feed_ids}
