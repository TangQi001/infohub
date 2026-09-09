"""The unified content model.

The whole point of this project is one timeline over sources that have nothing
in common on the wire -- an RSS item, a Telegram message, a GitHub Trending repo
and a Hacker News story. They are normalised into exactly two tables:

    Feed   -- something you subscribe to
    Entry  -- one readable item belonging to a feed

A collector's only job is to turn whatever it fetched into Entry rows. Adding a
new kind of source means writing one collector; the API and the UI do not change.

Two tables sit beside that timeline rather than inside it:

    Folder      -- a sidebar group the user made, which must exist even empty
    DailyReport -- one day's digest, written by the host-side agent runner
"""
from __future__ import annotations

import enum
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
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


class Folder(Base):
    """A user-defined sidebar group.

    Feeds keep carrying the folder *name* (Feed.folder) rather than a foreign
    key, because that is what every collector, seed and import path already
    writes, and because a feed whose group was deleted should degrade to
    "ungrouped" rather than break a constraint.

    What this table adds is everything a name alone cannot express: ordering, an
    icon, and existence. A group the user created but has not put anything in
    yet has to survive a reload, and a grouping derived purely from the feeds
    that happen to reference it cannot represent one.
    """

    __tablename__ = "folders"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    icon: Mapped[str] = mapped_column(String(16), default="")
    # Explicit ordering. The sidebar used to sort group names alphabetically,
    # which is an order nobody chose and nobody can change.
    sort_order: Mapped[int] = mapped_column(Integer, default=0, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FeedKind(str, enum.Enum):
    rss = "rss"
    telegram = "telegram"
    github_trending = "github_trending"
    hackernews = "hackernews"
    twitter = "twitter"
    reddit = "reddit"
    # One kind for every platform MediaCrawler drives; the platform is the first
    # segment of external_id ("xhs:search:AI 工具"). Giving each platform its own
    # kind would mean a new enum member, a new collector registration and a new
    # UI label for what is one integration behind one set of credentials.
    mediacrawler = "mediacrawler"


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

    # Position within its group. Ties break on title, so the feeds that predate
    # this column (all of them at 0) still come out in a stable order.
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    # Whether the pain-point scorer should look at this feed's entries. Off by
    # default: scoring the whole timeline would spend tokens reading release
    # notes. Reddit and MediaCrawler feeds turn it on when they are created.
    pain_scan: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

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

    # -- pain-point scoring --------------------------------------------------
    # 0-100 composite, denormalised out of pain_json so the radar can rank in
    # the database instead of pulling every row into Python to sort it.
    pain_score: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    pain_json: Mapped[str | None] = mapped_column(Text, default=None)
    # Same role as translated_at: set even when the verdict is "not a pain
    # point", so a no is remembered rather than re-bought on every pass.
    pain_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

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


class ReportStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    ready = "ready"
    failed = "failed"


class DailyReport(Base):
    """One day's digest.

    The row is created empty and `pending` by whoever asks for a report -- the
    worker on a schedule, or the user pressing the button. It is filled in later
    by the host-side runner, which is the only process that can reach the `pi`
    CLI: the API and worker are containers, the agent is a host binary, and this
    table is the queue between them. That split is the only reason `status`
    exists at all.
    """

    __tablename__ = "daily_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    # The day being reported on, in the report timezone -- a date, not an
    # instant. One report per day is the whole contract, so this is unique.
    report_date: Mapped[date] = mapped_column(Date, unique=True, index=True)

    status: Mapped[ReportStatus] = mapped_column(
        Enum(ReportStatus, native_enum=False), default=ReportStatus.pending, index=True
    )

    # The structured digest as a JSON document; services/reports.py owns the
    # shape. Text rather than JSONB because nothing queries into it -- it is
    # read whole, by one reader, and rendered.
    payload: Mapped[str | None] = mapped_column(Text, default=None)

    model: Mapped[str | None] = mapped_column(String(120), default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    entry_count: Mapped[int] = mapped_column(Integer, default=0)

    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # When the runner claimed it. A row stuck in `running` past the claim
    # timeout is offered again, so a runner killed mid-generation does not park
    # that day forever.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class CreateTaskKind(str, enum.Enum):
    """The two CreateHub modes.

    material -- one starred entry turned into a video about that article/repo.
    daily    -- one day's daily report turned into a "what happened today" video.
    """

    material = "material"
    daily = "daily"


class CreateTaskStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    ready = "ready"
    failed = "failed"


class CreateTask(Base):
    """One item in the CreateHub video queue.

    Same split as DailyReport: the UI and API only ever enqueue and read --
    containers cannot reach the agent -- and the host-side CreateHub runner
    claims, drives Video Auto Runtime through a headless `pi` session, and
    posts the result back through the API.

    A task snapshot carries everything the prompt needs (title, source, url,
    extra), so the runner is a dumb pipe: it renders a template and runs `pi`.
    The entry it came from is referenced, not joined at read time everywhere,
    because retention may prune the entry long after the video is done.
    """

    __tablename__ = "create_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)

    kind: Mapped[CreateTaskKind] = mapped_column(
        Enum(CreateTaskKind, native_enum=False), index=True
    )
    status: Mapped[CreateTaskStatus] = mapped_column(
        Enum(CreateTaskStatus, native_enum=False), default=CreateTaskStatus.pending, index=True
    )

    # Exactly one of these is set, matching `kind`. Both are nullable in the
    # schema (the entry may be pruned later; the report row may be re-made),
    # with partial unique indexes below doing the real "one task per thing".
    entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("entries.id", ondelete="SET NULL"), default=None
    )
    report_date: Mapped[date | None] = mapped_column(Date, default=None)

    # Filesystem-safe project slug handed to the Video Auto Runtime; idempotent
    # re-runs of the same task land in the same project directory.
    slug: Mapped[str] = mapped_column(String(160), unique=True)

    title: Mapped[str] = mapped_column(String(600), default="")
    source: Mapped[str | None] = mapped_column(String(200), default=None)
    url: Mapped[str | None] = mapped_column(String(2000), default=None)
    # Summary / body snippet / report JSON -- the prompt's 补充信息 block.
    extra: Mapped[str | None] = mapped_column(Text, default=None)

    model: Mapped[str | None] = mapped_column(String(120), default=None)
    # Absolute path of the finalized mp4 inside the InfoHub store.
    video_path: Mapped[str | None] = mapped_column(String(500), default=None)
    final_phase: Mapped[str | None] = mapped_column(String(60), default=None)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)

    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    __table_args__ = (
        # One video per starred entry, ever; re-starring re-queues the failed
        # row instead of making a second one. Partial (not full) unique: NULL
        # entry_ids (daily tasks) must not collide on NULL.
        Index(
            "uq_create_task_entry",
            "entry_id",
            unique=True,
            postgresql_where=text("entry_id IS NOT NULL"),
        ),
        Index(
            "uq_create_task_report_date",
            "report_date",
            unique=True,
            postgresql_where=text("report_date IS NOT NULL"),
        ),
    )
