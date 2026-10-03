"""Bulk-add feeds from a file or stdin.

Adding thirty Telegram channels one at a time through the UI is miserable, so:

    docker compose run --rm -T worker python -m app.add_feeds --kind telegram --folder TG < list.txt

Each input line is `external_id` optionally followed by a tab or two spaces and a
title:

    -1001234567890	Some Channel
    @durov
    https://example.com/feed.xml   Example Blog

Lines starting with # and blank lines are ignored. Existing feeds are skipped,
so re-running the same list is safe.

A whole preset from app/presets/ (the demand radar is one) goes in with:

    docker compose run --rm -T worker python -m app.add_feeds --preset demand_radar
"""
from __future__ import annotations

import argparse
import re
import sys

from sqlalchemy import select

from .db import init_db, session_scope
from .models import Feed, FeedKind
from .services import presets

SPLIT = re.compile(r"\t+|\s{2,}")


def parse_line(line: str) -> tuple[str, str | None] | None:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    parts = SPLIT.split(line, maxsplit=1)
    external_id = parts[0].strip()
    title = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
    return (external_id, title) if external_id else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=[k.value for k in FeedKind])
    parser.add_argument("--folder", default=None, help="folder to file them under")
    parser.add_argument("--file", default="-", help="input file, or - for stdin")
    parser.add_argument("--preset", default=None,
                        help="add a preset from app/presets/ instead: " + ", ".join(p["name"] for p in presets.available()))
    args = parser.parse_args()

    if args.preset:
        init_db()
        with session_scope() as db:
            result = presets.apply(db, args.preset)
        print(f"added {result['added']}, skipped {result['skipped']} already present")
        return 0
    if not args.kind:
        parser.error("--kind is required unless --preset is given")

    stream = sys.stdin if args.file == "-" else open(args.file, encoding="utf-8")
    try:
        rows = [p for p in (parse_line(line) for line in stream) if p]
    finally:
        if stream is not sys.stdin:
            stream.close()

    if not rows:
        print("nothing to add (empty input)", file=sys.stderr)
        return 1

    kind = FeedKind(args.kind)
    init_db()
    added = skipped = 0
    with session_scope() as db:
        existing = set(
            db.execute(select(Feed.external_id).where(Feed.kind == kind)).scalars()
        )
        for external_id, title in rows:
            if external_id in existing:
                skipped += 1
                continue
            db.add(
                Feed(
                    kind=kind,
                    external_id=external_id,
                    title=title or external_id,
                    folder=args.folder,
                )
            )
            existing.add(external_id)
            added += 1

    print(f"added {added}, skipped {skipped} already present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
