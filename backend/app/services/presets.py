"""Feed presets: a named bundle of feeds added in one go.

A preset is a JSON file in app/presets/. It exists so that a use case which
needs forty feeds -- the demand radar searches a dozen phrases on six sources
-- is one click in the sidebar (or one command) on a fresh install instead of
forty trips through the add-feed form. After that the feeds are ordinary
feeds: rename, delete or add more in the sidebar as usual.

Re-applying a preset is safe. A feed that already exists (same kind and
external_id) is left exactly as it is, so edits made since are kept.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Feed, FeedKind, Folder

PRESET_DIR = Path(__file__).resolve().parent.parent / "presets"


def available() -> list[dict[str, Any]]:
    out = []
    for path in sorted(PRESET_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        out.append({
            "name": path.stem,
            "title": data.get("title") or path.stem,
            "description": data.get("description") or "",
            "count": len(data.get("feeds") or []),
        })
    return out


def load(name: str) -> dict[str, Any]:
    path = PRESET_DIR / f"{name}.json"
    # The name comes from a URL; only files that are actually in the directory.
    if path.parent != PRESET_DIR or not path.is_file():
        raise KeyError(name)
    return json.loads(path.read_text(encoding="utf-8"))


def apply(db: Session, name: str) -> dict[str, int]:
    """Add the preset's feeds that are missing. Returns counts."""
    preset = load(name)
    folder = (preset.get("folder") or "").strip() or None
    pain_scan = bool(preset.get("pain_scan"))

    if folder and db.execute(select(Folder).where(Folder.name == folder)).scalar_one_or_none() is None:
        last = db.scalar(select(func.max(Folder.sort_order)))
        db.add(Folder(name=folder, sort_order=(last or 0) + 1))

    order = db.scalar(select(func.max(Feed.sort_order)).where(Feed.folder == folder)) or 0
    added = skipped = 0
    for spec in preset.get("feeds") or []:
        kind = FeedKind(spec["kind"])
        external_id = str(spec["external_id"]).strip()
        exists = db.execute(
            select(Feed.id).where(Feed.kind == kind, Feed.external_id == external_id)
        ).first()
        if exists:
            skipped += 1
            continue
        order += 1
        db.add(Feed(
            kind=kind,
            external_id=external_id,
            title=spec.get("title") or external_id,
            folder=folder,
            sort_order=order,
            pain_scan=bool(spec.get("pain_scan", pain_scan)),
        ))
        added += 1
    db.flush()
    return {"added": added, "skipped": skipped}
