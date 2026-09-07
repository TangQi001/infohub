"""First-run defaults.

A fresh install should show something in the timeline without the user having
to add anything, so GitHub Trending and Hacker News are created on first start.
Only ever inserted when the feeds table is empty of that kind -- deleting a
seeded feed makes it stay deleted.
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Feed, FeedKind

logger = logging.getLogger(__name__)

DEFAULTS: list[tuple[FeedKind, str, str, str]] = [
    (FeedKind.github_trending, "", "GitHub Trending · All", "Tech"),
    (FeedKind.github_trending, "python:daily", "GitHub Trending · Python", "Tech"),
    (FeedKind.hackernews, "front_page", "Hacker News · Front Page", "Tech"),
]

# Marks that seeding already happened, so removing a default feed does not make
# it come back on the next restart.
SENTINEL_KIND = FeedKind.rss
SENTINEL_ID = "__seeded__"


def seed_default_feeds(db: Session) -> None:
    already = db.execute(
        select(Feed.id).where(Feed.kind == SENTINEL_KIND, Feed.external_id == SENTINEL_ID)
    ).scalar_one_or_none()
    if already:
        return

    for kind, external_id, title, folder in DEFAULTS:
        exists = db.execute(
            select(Feed.id).where(Feed.kind == kind, Feed.external_id == external_id)
        ).scalar_one_or_none()
        if not exists:
            db.add(Feed(kind=kind, external_id=external_id, title=title, folder=folder))

    db.add(
        Feed(
            kind=SENTINEL_KIND,
            external_id=SENTINEL_ID,
            title="(internal marker)",
            is_active=False,
        )
    )
    logger.info("seeded default feeds")
