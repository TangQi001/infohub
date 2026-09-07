"""Telegram collector.

Unlike the other collectors this one runs a whole pass in a single event loop
with a single client, because that is how Telethon wants to be used -- one
connection, many chats.

Two deliberate differences from the older tg-monitor implementation, both of
which were measured to be the reason its throughput collapsed:

1. No per-message ``GetFullUserRequest``. The old code fetched the sender's
   profile for every single message with no cache: 615,924 calls over 30 days
   for only 39,573 distinct senders -- roughly 94% of them redundant, on a
   serial pipeline. Sender display names already arrive inside the getHistory
   response, so ``message.sender`` costs nothing extra and is used instead.
2. Chats are processed with bounded concurrency rather than strictly one at a
   time, so one slow chat cannot stall the whole pass.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Feed, FeedKind
from .base import EntryDraft, upsert_entries

logger = logging.getLogger(__name__)

# Telegram tolerates a handful of concurrent history reads from one session;
# beyond that it starts returning FloodWait.
MAX_CONCURRENT_CHATS = 4


def _sender_name(message) -> str | None:
    """Display name for the author, using only what the response already carried.

    Never triggers a network call: Telethon fills `message.sender` from the
    users[]/chats[] arrays that come back with the same getHistory response.
    """
    sender = getattr(message, "sender", None)
    if sender is None:
        return None
    name = " ".join(
        part for part in (getattr(sender, "first_name", None), getattr(sender, "last_name", None)) if part
    ).strip()
    return name or getattr(sender, "username", None) or getattr(sender, "title", None)


async def _fetch_chat(client, feed_id: int, chat_ref: str, cursor: str | None) -> tuple[int, list[EntryDraft], str | None, str | None]:
    """Read new messages for one chat. Returns (feed_id, drafts, new_cursor, error)."""
    from telethon import utils as tl_utils  # noqa: F401  (import cost stays in the worker)

    try:
        entity = await client.get_entity(int(chat_ref) if chat_ref.lstrip("-").isdigit() else chat_ref)
        min_id = int(cursor) if cursor and cursor.isdigit() else 0

        drafts: list[EntryDraft] = []
        highest = min_id
        kwargs = {"limit": settings.telegram_batch}
        if min_id:
            kwargs.update({"min_id": min_id, "reverse": True})

        async for message in client.iter_messages(entity, **kwargs):
            text = (message.message or "").strip()
            if not text and not message.media:
                continue
            highest = max(highest, message.id)

            published = message.date or datetime.now(timezone.utc)
            title = text.split("\n", 1)[0][:200] if text else "(media)"
            drafts.append(
                EntryDraft(
                    external_id=str(message.id),
                    title=title,
                    url=None,
                    author=_sender_name(message),
                    content_html=f"<p>{text}</p>" if text else None,
                    content_text=text or None,
                    published_at=published,
                )
            )
        return feed_id, drafts, (str(highest) if highest else None), None
    except Exception as exc:
        return feed_id, [], None, f"{type(exc).__name__}: {exc}"


async def _run_pass(targets: list[tuple[int, str, str | None]]) -> dict[int, tuple[list[EntryDraft], str | None, str | None]]:
    from telethon import TelegramClient

    if not settings.telegram_api_id or not settings.telegram_api_hash:
        raise RuntimeError("INFOHUB_TELEGRAM_API_ID / API_HASH are not set")

    session_path = settings.session_dir / settings.telegram_session_name
    proxy = None
    if settings.proxy_or_none:
        # Telethon wants a tuple, not a URL.
        import urllib.parse

        parsed = urllib.parse.urlparse(settings.http_proxy)
        if parsed.hostname and parsed.port:
            import socks  # provided by PySocks

            scheme = socks.HTTP if parsed.scheme.startswith("http") else socks.SOCKS5
            proxy = (scheme, parsed.hostname, parsed.port)

    client = TelegramClient(str(session_path), settings.telegram_api_id, settings.telegram_api_hash, proxy=proxy)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError(
                "Telegram session is not authorised. Run: docker compose run --rm worker python -m app.tg_login"
            )

        semaphore = asyncio.Semaphore(MAX_CONCURRENT_CHATS)

        async def guarded(feed_id: int, ref: str, cursor: str | None):
            async with semaphore:
                return await _fetch_chat(client, feed_id, ref, cursor)

        results = await asyncio.gather(*(guarded(*t) for t in targets))
        return {fid: (drafts, cursor, err) for fid, drafts, cursor, err in results}
    finally:
        await client.disconnect()


def collect_telegram(db: Session) -> int:
    """Run one Telegram pass over every active telegram feed."""
    if not settings.telegram_enabled:
        return 0

    feeds = list(
        db.execute(
            select(Feed).where(Feed.kind == FeedKind.telegram, Feed.is_active.is_(True))
        ).scalars()
    )
    if not feeds:
        return 0

    targets = [(f.id, f.external_id, f.cursor) for f in feeds]
    outcome = asyncio.run(_run_pass(targets))

    total = 0
    now = datetime.now(timezone.utc)
    for feed in feeds:
        drafts, cursor, error = outcome.get(feed.id, ([], None, "no result"))
        feed.last_fetched_at = now
        if error:
            feed.last_error = error[:2000]
            feed.error_count += 1
            if feed.error_count >= 10:
                feed.is_active = False
            continue
        feed.last_error = None
        feed.error_count = 0
        total += upsert_entries(db, feed, drafts)
        if cursor:
            feed.cursor = cursor

    logger.info("telegram pass done feeds=%d added=%d", len(feeds), total)
    return total
