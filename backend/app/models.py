"""The unified content model.

The whole point of this project is one timeline over sources that have nothing
in common on the wire -- an RSS item, a Telegram message, a GitHub Trending repo
and a Hacker News story. They are normalised into exactly two tables:

    Feed   -- something you subscribe to
    Entry  -- one readable item belonging to a feed

A collector's only job is to turn whatever it fetched into Entry rows. Adding a
new kind of source means writing one collector; the API and the UI do not change.
"""
from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class AppSetting(Base):
    """Runtime-tunable settings, overriding the environment defaults.

    Anything a user should be able to change from the settings page lives here
    rather than in .env, so changing the translation language does not mean
    editing a file and restarting containers. Env vars remain the fallback and
    the way to seed a fresh deployment.
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class FeedKind(str, enum.Enum):
    rss = "rss"
    telegram = "telegram"
    github_trending = "github_trending"
    hackernews = "hackernews"
    twitter = "twitter"


class Feed(Base):
    __tablename__ = "feeds"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[FeedKind] = mapped_column(Enum(FeedKind, native_enum=False), index=True)

    # Stable identifier within a kind: the feed URL for rss, the chat id for
    # telegram, "python/daily" for github_trending, "top" for hackernews.
    external_id: Mapped[str] = mapped_column(String(500))

    title: Mapped[str] = mapped_column(String(300))
    site_url: Mapped[str | None] = mapped_column(String(1000), default=None)
    icon_url: Mapped[str | None] = mapped_column(String(1000), default=None)
    folder: Mapped[str | None] = mapped_column(String(120), index=True, default=None)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    # Collector-private resume point. Telegram stores the last synced message id
    # here so a pass only asks for what it has not seen; RSS does not use it.
    cursor: Mapped[str | None] = mapped_column(String(200), default=None)

    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_error: Mapped[str | None] = mapped_column(Text, default=None)
    # Consecutive failures; used to back off noisy dead feeds.
    error_count: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    entries: Mapped[list["Entry"]] = relationship(back_populates="feed", cascade="all, delete-orphan")

    __table_args__ = (UniqueConstraint("kind", "external_id", name="uq_feed_kind_external"),)


class Entry(Base):
    __tablename__ = "entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    feed_id: Mapped[int] = mapped_column(ForeignKey("feeds.id", ondelete="CASCADE"), index=True)

    # Dedupe key within a feed: the RSS guid, the telegram message id, the repo
    # full name, the HN item id.
    external_id: Mapped[str] = mapped_column(String(500))

    title: Mapped[str] = mapped_column(String(600), default="")
    url: Mapped[str | None] = mapped_column(String(2000), default=None)
    author: Mapped[str | None] = mapped_column(String(300), default=None)

    content_html: Mapped[str | None] = mapped_column(Text, default=None)
    # Plain text, used for search, summarisation and translation.
    content_text: Mapped[str | None] = mapped_column(Text, default=None)

    summary: Mapped[str | None] = mapped_column(Text, default=None)

    # Bilingual pair. The originals above are never overwritten; these hold the
    # translated versions so the reader can show both.
    title_translated: Mapped[str | None] = mapped_column(String(900), default=None)
    translation: Mapped[str | None] = mapped_column(Text, default=None)

    # Set once the auto-translator has considered this entry, whether or not it
    # produced anything. Without it, entries that are already in the target
    # language (or that legitimately have no body) would be retried forever.
    translated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    is_read: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_starred: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    feed: Mapped[Feed] = relationship(back_populates="entries")

    __table_args__ = (
        UniqueConstraint("feed_id", "external_id", name="uq_entry_feed_external"),
        # The timeline query: newest first, optionally filtered by unread.
        Index("ix_entry_timeline", "published_at", "is_read"),
    )
