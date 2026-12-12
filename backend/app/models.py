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
    Float,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


from .services.secret_values import EncryptedText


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
    # 多用户（2026-12-05）：分组是每个人自己的；名字在同一个人里唯一。
    owner_id: Mapped[int | None] = mapped_column(Integer, index=True, default=None)
    name: Mapped[str] = mapped_column(String(120))
    icon: Mapped[str] = mapped_column(String(16), default="")
    # Explicit ordering. The sidebar used to sort group names alphabetically,
    # which is an order nobody chose and nobody can change.
    sort_order: Mapped[int] = mapped_column(Integer, default=0, index=True)
    # 文件夹级 AI 每日日报（2026-12-06）：在分组「…」菜单里可开关，开启后每天定时总结本分组内容。
    daily_digest_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    daily_digest_hour: Mapped[int] = mapped_column(Integer, default=8, server_default=text("8"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_folder_owner_name"),)


class ChannelModule(Base):
    """「信息渠道」里用户自建的模块：一组网站的集合，例如「审美网站」（2026-12-03）。

    和分组（Folder）是两个维度：分组是侧栏里怎么排，模块是这些网站属于哪个渠道、在设置里在哪管理、
    侧栏「模块」里点进去只看它的内容。Feed.module_id 指向这里；删模块只把源的 module_id 清空，不删源。
    """

    __tablename__ = "channel_modules"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(Integer, index=True, default=None)
    name: Mapped[str] = mapped_column(String(60))
    icon: Mapped[str] = mapped_column(String(16), default="🧩")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_channel_module_owner_name"),)


class FeedSubscription(Base):
    """谁订了哪个源（多用户，2026-12-05）。

    Feed 是全站共享的「源」：同一个 RSS 只抓一次，翻译、AI 页面、痛点分数存在 Entry 上大家共用。
    每个人自己的那部分——显示名、分组、排序、常用、图标、模块、暂停、两个耗 AI 的开关——都在这里。
    Feed 上同名的老列（folder、sort_order……）只剩迁移前的历史值，阅读接口不再读它们。
    """

    __tablename__ = "feed_subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    feed_id: Mapped[int] = mapped_column(ForeignKey("feeds.id", ondelete="CASCADE"), index=True)
    # None = 用源本身的标题。
    title: Mapped[str | None] = mapped_column(String(300), default=None)
    folder: Mapped[str | None] = mapped_column(String(120), default=None)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False)
    icon: Mapped[str | None] = mapped_column(String(1000), default=None)
    module_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    pain_scan: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_page_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_page_prompt: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("user_id", "feed_id", name="uq_subscription_user_feed"),)


class EntryState(Base):
    """一个人对一篇文章的已读 / 收藏（多用户，2026-12-05）。没有这一行 = 未读、未收藏。"""

    __tablename__ = "entry_states"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True, index=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    is_starred: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (Index("ix_entry_states_user_starred", "user_id", "is_starred"),)


class Membership(Base):
    """付费会员（2026-12-05）：现在只有一档「创作者」，到期时间之前算有效。没有这一行 = 免费用户。"""

    __tablename__ = "memberships"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    plan: Mapped[str] = mapped_column(String(20), default="creator")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class RedeemCode(Base):
    """兑换码：管理员批量生成，在任意渠道卖，用户在网站里兑换。只存哈希，明文只在生成时返回一次。"""

    __tablename__ = "redeem_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # 明文的最后 4 位，管理员列表里辨认用。
    hint: Mapped[str] = mapped_column(String(8), default="")
    plan: Mapped[str] = mapped_column(String(20), default="creator")
    days: Mapped[int] = mapped_column(Integer)
    batch: Mapped[str] = mapped_column(String(60), default="", index=True)
    note: Mapped[str] = mapped_column(String(200), default="")
    used_by: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BillingEvent(Base):
    """会员变动流水：兑换、管理员赠送 / 扣减、以后的在线支付。ref 唯一，同一笔不会记两次（支付回调会重发）。"""

    __tablename__ = "billing_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    plan: Mapped[str] = mapped_column(String(20), default="creator")
    days: Mapped[int] = mapped_column(Integer, default=0)
    ref: Mapped[str] = mapped_column(String(120), unique=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    expires_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class UsageCounter(Base):
    """按人按天的次数计数（2026-12-05）：阅读器里手动点的摘要 / 翻译 / AI 页面，按套餐限次。"""

    __tablename__ = "usage_counters"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class FeedKind(str, enum.Enum):
    rss = "rss"
    website = "website"
    telegram = "telegram"
    github_trending = "github_trending"
    hackernews = "hackernews"
    twitter = "twitter"
    reddit = "reddit"
    # 老的 MediaCrawler 边车（2026-10-10 拿掉）。browser 容器第一次启动时把这类源改成 social_search；
    # 枚举值留着，只为读得出没迁移的老行。
    mediacrawler = "mediacrawler"
    # 抖音网页热搜榜：匿名接口，直连不走代理（collectors/douyin_hot.py）。
    douyin_hot = "douyin_hot"
    # 小红书热榜，经第三方公开接口 60s.viki.moe —— 第三方，随时可能失效（collectors/xhs_hot_60s.py）。
    xhs_hot_60s = "xhs_hot_60s"
    # Filled from outside: collectors that need a logged-in browser run on the
    # desktop and POST their drafts to /api/feeds/{id}/entries. The worker never
    # fetches these, so there is deliberately no entry in worker.COLLECTORS.
    push = "push"
    # 需求雷达：按关键词搜「有人在找工具 / 愿意付钱」的帖子，默认开痛点扫描。
    # external_id 就是搜索词（v2ex 是节点名、epwk 是任务大厅的分类路径），
    # 想换方向在侧栏加删源即可，不用改代码。
    x_search = "x_search"  # X 搜索，twscrape + 一个 X 账号的 auth_token
    xhs_search = "xhs_search"  # 小红书搜索（browser 容器里用小红书的搜索号搜，modules/browser/collect.py）
    v2ex = "v2ex"  # V2EX 节点最新主题（公开 API）
    epwk = "epwk"  # 一品威客任务大厅（公开页面，只看第一页）
    # 国内平台搜索：external_id 是「平台:搜索词」（douyin / bilibili / kuaishou / xiaohongshu），browser 容器里搜。
    social_search = "social_search"
    # 审美专栏：设计灵感站点每天固定钟点抓一轮（collectors/design.py）。external_id 是站点名：
    # behance / awwwards 走官方 RSS（worker 里抓），dribbble 要过人机校验，在 browser 容器里用浏览器抓。
    design = "design"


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
    # 属于哪个「信息渠道」模块（ChannelModule.id）；None = 不在任何自建模块里。不加外键：删模块时源降级成无模块。
    module_id: Mapped[int | None] = mapped_column(Integer, index=True, default=None)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    # Position within its group. Ties break on title, so the feeds that predate
    # this column (all of them at 0) still come out in a stable order.
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    # Whether the pain-point scorer should look at this feed's entries. Off by
    # default: scoring the whole timeline would spend tokens reading release
    # notes. Reddit and MediaCrawler feeds turn it on when they are created.
    pain_scan: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    ai_page_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_page_prompt: Mapped[str | None] = mapped_column(Text, default=None)

    # 「常用源」：侧栏右键收藏的源，钉在分组上面。存在服务端而不是浏览器里，
    # 和分组一样换台设备也还在。
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False)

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

    # Full web pages are cached separately from the publisher's feed excerpt.
    # These fields also form a durable queue consumed by the browser service.
    page_content_html: Mapped[str | None] = mapped_column(Text, default=None)
    page_content_text: Mapped[str | None] = mapped_column(Text, default=None)
    page_status: Mapped[str | None] = mapped_column(String(20), default=None)
    page_error: Mapped[str | None] = mapped_column(Text, default=None)
    page_final_url: Mapped[str | None] = mapped_column(String(2000), default=None)
    page_method: Mapped[str | None] = mapped_column(String(80), default=None)
    page_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    page_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    page_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    page_attempts: Mapped[int] = mapped_column(Integer, default=0)
    page_priority: Mapped[int] = mapped_column(Integer, default=0)

    summary: Mapped[str | None] = mapped_column(Text, default=None)
    # A generated reading page is stored separately from the publisher's body.
    ai_page_json: Mapped[str | None] = mapped_column(Text, default=None)
    ai_page_prompt: Mapped[str | None] = mapped_column(Text, default=None)
    ai_page_status: Mapped[str | None] = mapped_column(String(20), default=None)
    ai_page_error: Mapped[str | None] = mapped_column(Text, default=None)
    ai_page_source_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    ai_page_model: Mapped[str | None] = mapped_column(String(300), default=None)
    ai_page_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    ai_page_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    ai_page_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    ai_page_attempts: Mapped[int] = mapped_column(Integer, default=0)
    ai_page_priority: Mapped[int] = mapped_column(Integer, default=0)

    # Bilingual pair. The originals above are never overwritten; these hold the
    # translated versions so the reader can show both.
    title_translated: Mapped[str | None] = mapped_column(String(900), default=None)
    translation: Mapped[str | None] = mapped_column(Text, default=None)
    translation_source_chars: Mapped[int | None] = mapped_column(Integer, default=None)
    translation_target_lang: Mapped[str | None] = mapped_column(String(40), default=None)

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
    """The CreateHub modes.

    material -- one starred entry turned into a video about that article/repo.
    daily    -- one day's daily report turned into a "what happened today" video.
    tutorial -- one section of a ready-made illustrated tutorial
                (pipeline/content-factory/tutorial-library.mjs) turned into a how-to video.
    upload   -- a pack of files the user uploaded in the workbench (text + images);
                only the beatreel engine makes these.
    file     -- one file or folder picked in the workbench 文件 page (a tutorial
                draft, notes, an old material folder); beatreel only, like upload.
    """

    material = "material"
    daily = "daily"
    tutorial = "tutorial"
    upload = "upload"
    file = "file"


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

    lease_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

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
    # 这条任务是怎么进队列的：star 收藏、auto 从日报自动挑、report 日报片、manual 手动排。
    # 用来展示，也用来算额度——「每份日报自动挑几条」只数 auto，不能把人亲手收藏的算进去。
    # 这一列加上之前排的任务是 NULL。
    origin: Mapped[str | None] = mapped_column(String(20), default=None)

    model: Mapped[str | None] = mapped_column(String(120), default=None)
    # Absolute path of the finalized mp4 inside the InfoHub store.
    video_path: Mapped[str | None] = mapped_column(String(500), default=None)
    final_phase: Mapped[str | None] = mapped_column(String(60), default=None)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)

    # 这条任务被交给 agent 跑过几次。认领时 +1，不是入队时——入队可能被
    # 周期性扫描调用很多次，只有真正开跑才算一次。超过 MAX_ATTEMPTS 之后
    # 队列不再复活它（见 services/createhub.py），因为同一条任务连着失败
    # 三次，第四次也会失败，而每次都是几小时的付费会话。
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    # 节点式视频管线（2026-10-05，docs/flows.md）排的任务：哪条管线、排的那一刻这条管线的设置快照
    # （engine / beatreel_template / screenshots / brief / auto_upload / upload_platforms / accounts …，JSON）。
    # 认领时盖在全局 job_options 上交给 runner（createhub.options_for_task）。别的来路排的任务两列都是 NULL。
    pipeline_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    options: Mapped[str | None] = mapped_column(Text, default=None)
    # 谁排的（多用户，2026-10-09）：users.id。NULL = 管理员（加这一列之前的任务、日报和管线排的任务）。
    # 普通成员只看得到、动得了自己的任务。
    owner_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)

    # 稿件台进数据库（M6，2026-10-09，docs/modules.md「M6 规格」）：一条内容从出片到发布都记在这一行。
    script: Mapped[str | None] = mapped_column(Text, default=None)
    # JSON：{title, title_short, desc, tags[], engine_job, unsourced[]}——发布用的标题、简介、话题。
    meta: Mapped[str | None] = mapped_column(Text, default=None)
    # review 待确认 / approved 通过 / rejected 退回 / archived 迁移来的老片子；没出片时是 NULL。
    review_status: Mapped[str | None] = mapped_column(String(20), default=None, index=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    reviewed_by: Mapped[int | None] = mapped_column(Integer, default=None)
    # JSON：{平台: 账号key}。
    publish_targets: Mapped[str | None] = mapped_column(Text, default=None)
    # NULL 没排 / queued / publishing / done / partial / failed（M7 发布队列读写）。
    publish_status: Mapped[str | None] = mapped_column(String(20), default=None, index=True)
    # JSON：{平台: {status, url, at, error}}。
    publish_results: Mapped[str | None] = mapped_column(Text, default=None)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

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


class OpsRequest(Base):
    """One thing the web UI asked the host to do (工作台助手, ops/ops_runner.py).

    Same container/host split as reports and videos: the API cannot run the
    Node pipeline scripts or write the factory directory (those mounts are
    read-only on purpose), so a button in the workbench records a request here
    and the host-side runner claims it, does it and posts the result back.
    Only a fixed list of actions exists (OPS_ACTIONS in api/workbench.py); a
    request is data, never a command line.
    """

    __tablename__ = "ops_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    action: Mapped[str] = mapped_column(String(40), index=True)
    payload: Mapped[str | None] = mapped_column(Text, default=None)
    # pending -> running -> done | failed
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    result: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class UserPreference(Base):
    __tablename__ = "user_preferences"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    preferences: Mapped[str] = mapped_column(Text, default="{}")


class VideoPipeline(Base):
    """一条视频管线：指向一个文件夹，按天把里面的东西一个个做成视频。

    文件夹的直接子项就是一条条视频（子文件夹一条、md/txt 一条），按名字排。
    做没做过不另记：按 createhub.slug_for_file(root, 子项路径) 查 create_tasks，
    和工作台「文件」页手动排的是同一个 slug，所以手动做过的管线不会再做一遍。
    排片在 worker 的 pipeline_pass（services/pipelines.py）。
    """

    __tablename__ = "video_pipelines"
    owner_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    # services/file_roots.py 的 FILE_ROOTS 键，加上根下的相对路径（posix，"" 就是根本身）。
    root: Mapped[str] = mapped_column(String(20))
    path: Mapped[str] = mapped_column(String(1000), default="")
    per_day: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    # 每条视频都带上的要求，原样交给 beatreel（和「文件」页手动排时填的要求是同一个字段）。
    brief: Mapped[str] = mapped_column(Text, default="")
    # 新建的管线默认关着：开了就会每天花钱出片，得人看过再开。
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # 节点式管线的图（JSON，格式见 docs/flows.md）。NULL = 2026-10-03 的老文件夹管线，
    # 还按上面 root/path/per_day/brief 由 services/pipelines.pipeline_pass 排（迁移后应该没有）。
    graph: Mapped[str | None] = mapped_column(Text, default=None)
    # 定时触发上次跑在哪天：{"节点 id": "YYYY-MM-DD"}（北京时间 / 日报时区）。一天一个触发只跑一次。
    last_fired: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PipelineRun(Base):
    """视频管线跑的一次（docs/flows.md「一次运行」）。

    事件触发（日报生成完、收藏一篇）在接口里只记一条 pending，worker 一分钟内执行——不拖慢那个请求；
    定时触发由 worker 自己记、自己跑；手动触发在请求里直接跑（有 AI 挑选节点的除外，留给 worker）。
    log 是每个节点进/出多少条、说明和出错：{"n2": {"in": 0, "out": 12, "msgs": [...], "error": null}}。
    """

    __tablename__ = "pipeline_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 不加外键：删管线时运行记录留着也无妨，查的时候按 pipeline_id 过滤。
    pipeline_id: Mapped[int] = mapped_column(Integer, index=True)
    # 从哪个触发节点出发；手动跑是 NULL（从每个触发节点出发）。
    trigger_node: Mapped[str | None] = mapped_column(String(20), default=None)
    # schedule / report / star / manual
    trigger_kind: Mapped[str] = mapped_column(String(20), default="manual")
    context: Mapped[str | None] = mapped_column(Text, default=None)
    # pending -> running -> done | failed
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    log: Mapped[str | None] = mapped_column(Text, default=None)
    task_ids: Mapped[str | None] = mapped_column(Text, default=None)
    summary: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class AssetGroup(Base):
    """工作台「文件」页的一个素材分组（2026-10-03）。

    分组只是一张「收藏夹」：组里的东西是对文件的引用（items），文件本身还在原来的根目录里；
    往组里上传的文件落在 uploads/groups/<组 id>/ 下，再作为引用加进来。
    tags 是用户自己加的键值标签（「客户=星联」「平台=抖音」），只用来归类和筛选，不影响出片。
    """

    __tablename__ = "asset_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    # JSON：[["客户", "星联"], ["平台", "抖音"]]。保持顺序、允许同一个键出现多次。
    tags: Mapped[str] = mapped_column(Text, default="[]")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AssetGroupItem(Base):
    """分组里的一项：services/file_roots.py 的某个根目录下的一个文件或文件夹。"""

    __tablename__ = "asset_group_items"
    __table_args__ = (UniqueConstraint("group_id", "root", "path", name="uq_asset_group_item"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("asset_groups.id", ondelete="CASCADE"), index=True)
    root: Mapped[str] = mapped_column(String(20))
    path: Mapped[str] = mapped_column(String(1000))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- 文章存档（2026-10-03）
# 单独再 import 一次：文件顶上那组 import 是别的改动的地盘，存档这几张表只往文件末尾追加。
from sqlalchemy import LargeBinary  # noqa: E402


class ArchiveDict(Base):
    """一本 zstd 字典：从同一类文章里抽样训练出来的「常见片段表」。

    条目平均只有几百字节，单篇压缩时压缩器刚开始认识这篇就结束了（实测 zstd 单篇只有 1.72 倍）；
    共用一本字典，它一开头就「见过」HTML 标签、链接前缀、来源模板这些反复出现的东西（2.8 倍）。
    字典一旦被文章用上就不能改也不能删，否则那些文章就解不开了；重训是新建一本。
    """

    __tablename__ = "archive_dicts"

    id: Mapped[int] = mapped_column(primary_key=True)
    # "entry"（InfoHub 条目）或 "web"（网络教程）：两类文章长得完全不同，各训各的。
    kind: Mapped[str] = mapped_column(String(10), index=True)
    size: Mapped[int] = mapped_column(Integer)
    samples: Mapped[int] = mapped_column(Integer, default=0)
    sample_bytes: Mapped[int] = mapped_column(Integer, default=0)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ArchiveDoc(Base):
    """存档里的一篇文章。列表和搜索要用的元数据是普通列，只有正文是压缩过的 bytea。

    不挂 entries 的外键：条目到期会被 prune() 删掉，存档要比它活得久。
    ref 是来源里的身份：条目是 entries.id（Postgres 的自增 id 不复用），网络教程是文件夹名。
    """

    __tablename__ = "archive_docs"
    __table_args__ = (
        UniqueConstraint("kind", "ref", name="uq_archive_kind_ref"),
        Index("ix_archive_kind_published", "kind", "published_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    ref: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(600), default="")
    url: Mapped[str | None] = mapped_column(String(2000), default=None)
    # 条目是订阅源的名字，网络教程是 frontmatter 里的「来源」（CSDN 之类）。
    source: Mapped[str | None] = mapped_column(String(300), default=None)
    author: Mapped[str | None] = mapped_column(String(300), default=None)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # 正文是什么格式："html" / "text"（条目二选一，见 services/archive.py）/ "md"（网络教程）。
    fmt: Mapped[str] = mapped_column(String(10), default="text")
    raw_size: Mapped[int] = mapped_column(Integer, default=0)
    stored_size: Mapped[int] = mapped_column(Integer, default=0)
    # NULL = 压的时候还没有字典（或者不用字典反而更小）。
    dict_id: Mapped[int | None] = mapped_column(
        ForeignKey("archive_dicts.id", ondelete="RESTRICT"), default=None, index=True
    )
    body: Mapped[bytes] = mapped_column(LargeBinary)
    # 原文的 sha256：网络教程靠它判断 index.md 改没改，没改就不重压。
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    # JSON：{"assets/img-01.png": "<sha256>"}，键是 Markdown 里原样写的路径。只有网络教程有。
    images: Mapped[str | None] = mapped_column(Text, default=None)
    archived_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ArchiveBlob(Base):
    """存档里的一张图，按原文件的 sha256 存一份：多篇教程引用同一张图只占一份地方。

    键是原文件的哈希（去重看的是「是不是同一个文件」），data 可能是无损转出来的 WebP，
    所以 data 的哈希不一定等于键；mime 记的是 data 实际的格式。
    """

    __tablename__ = "archive_blobs"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    mime: Mapped[str] = mapped_column(String(40))
    raw_size: Mapped[int] = mapped_column(Integer)
    stored_size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SocialAccount(Base):
    """一个自媒体账号（2026-10-05）。名字、定位（给 AI 挑号用）、属性、最近一次检查的结果，
    和**加密后的登录态**（2026-10-10 起，M2：浏览器会话模块管，不再放宿主机 social-auto-upload 的 cookie 文件）。
    每个号属于一个用户（owner_id；NULL = 管理员的老号），成员只能用自己的号发自己的片子。见 services/accounts.py。"""

    __tablename__ = "social_accounts"
    # 2026-12-05：唯一性从「全站 (platform, key)」改成「每人每种用途 (owner, platform, purpose, key)」——
    # 两个创作者都能有 douyin/main。owner_id 为空（管理员老号）按 0 算，免得 NULL 互不相等漏过去。
    # 老库上的 uq_social_account 约束在 db.py 里删掉、这个索引在那里补建。
    __table_args__ = (
        Index("uq_social_account_owner", text("coalesce(owner_id, 0)"), "platform", "purpose", "key", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(20), index=True)
    # 交给 sau 的 --account，也是 cookie 文件名的一部分：只许 [a-z0-9_-]。
    key: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(80), default="")
    # 定位 / 内容方向：AI 挑号时读它。
    note: Mapped[str] = mapped_column(Text, default="")
    # JSON：这个号收哪些内容类型（CreateHub 任务的 kind）；空 = 都收。
    kinds: Mapped[str] = mapped_column(Text, default="[]")
    # JSON：自由的键值属性 [["受众","新手"],["风格","口语"]]。
    tags: Mapped[str] = mapped_column(Text, default="[]")
    # 参与自动发布：关掉的号只在稿件台手动选。
    auto: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    logged_in: Mapped[bool | None] = mapped_column(Boolean, default=None)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 多用户（2026-10-10）：谁的号。NULL = 管理员的（加这一列之前建的号）。
    owner_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    # 浏览器会话模块（M2）：Playwright storage_state，services/vault.py 加密。B 站另存 biliup 的 cookie 格式。
    session_enc: Mapped[str | None] = mapped_column(Text, default=None)
    session_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # 账号连接（2026-12-05）：publish = 发布用（按人）；collect = 采集用（X 采集号、各平台搜索号，只许管理员建，
    # 它的登录态会被全站采集用到）。
    purpose: Mapped[str] = mapped_column(String(10), nullable=False, default="publish", server_default=text("'publish'"))
    # connected | expired | unknown | never：登录、定时检查、导入 Cookie、采集碰壁都会更新它。
    status: Mapped[str | None] = mapped_column(String(10), default="never")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_error: Mapped[str] = mapped_column(Text, default="")


class ArticlePost(Base):
    """一篇要发到图文平台（知乎、CSDN…）的文章（2026-10-09）。

    来源：网页上手写/粘贴（origin=manual）、视频管线里的「图文发布」节点（origin=pipe:<id>）。
    发布由宿主机的工作台助手（ops_runner 的 article_publish 动作）去做：账号的登录态在宿主机的
    social-auto-upload/cookies 里，发文章的代码在 pipeline/articles。
    targets = [{platform, account}]（account 是具体 key，已经挑好）；results 每个目标一条。
    """

    __tablename__ = "article_posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    markdown: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[str] = mapped_column(Text, default="[]")
    summary: Mapped[str] = mapped_column(Text, default="")
    cover: Mapped[str] = mapped_column(String(1000), default="")
    # 宿主机上 Markdown 里相对路径的图片所在目录（管线来的文章用；手写的没有，只能用图片网址）。
    assets_dir: Mapped[str] = mapped_column(String(1000), default="")
    # draft | publish：创建那一刻按设置（article_publish_mode）或调用方指定的定下来。
    # 内容是 AI 写的（或带 AI 辅助）：知乎发布时勾「包含 AI 辅助创作」的创作声明。
    ai_generated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    mode: Mapped[str] = mapped_column(String(10), default="draft")
    targets: Mapped[str] = mapped_column(Text, default="[]")
    # pending -> running -> done | partial | failed
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    results: Mapped[str] = mapped_column(Text, default="[]")
    detail: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = mapped_column(String(40), default="manual", index=True)
    # 管线去重用：同一个来源（比如同一篇日报条目）只排一次。手写的为空。
    slug: Mapped[str] = mapped_column(String(120), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class User(Base):
    """登录用户（多用户，2026-10-09）。

    两种角色：admin 什么都能做（就是原来单人用时的全部权限）；member 只能用 CreateHub 的
    上传素材、出片和看自己的成片（权限表在 services/auth.py 的 MEMBER_ROUTES）。
    密码只存 scrypt 哈希（services/auth.py），不存明文。
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(40), unique=True)
    # 自助注册时可填（2026-12-05），以后找回密码用；唯一但可空。
    email: Mapped[str | None] = mapped_column(String(200), unique=True, default=None)
    password_hash: Mapped[str] = mapped_column(String(300))
    # admin | member
    role: Mapped[str] = mapped_column(String(20), default="member")
    display_name: Mapped[str] = mapped_column(String(80), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    # 每天（北京时间）最多排几条出片任务；NULL = 用全局默认（设置键 member_daily_video_quota）。
    # 管理员不受限。出片是真花钱的，这个闸门不能省。
    daily_video_quota: Mapped[int | None] = mapped_column(Integer, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class UserSession(Base):
    """一次登录。cookie 里放随机令牌，库里只存它的 sha256，库泄露了也拿不到能用的令牌。"""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IntegrationToken(Base):
    """A revocable administrator credential for a limited set of API routes."""

    __tablename__ = "integration_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[str] = mapped_column(String(250))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AIProvider(Base):
    """一家模型供应商（M4 AI 代理层，2026-10-09，docs/modules.md）。

    管理员在后台填，所有用户共用（出片和 AI 花的是管理员的 key，成员按额度用）。
    模型写成 `<name>/<model>`：设置里的 model_* 键、管线节点里的模型字段都是这个格式。
    api_style 对应 OpenAI 的两种接口：chat（/chat/completions）和 responses（/responses）。
    从 pi 的 ~/.pi/agent/models.json 导入的时候照抄它的 api 字段（ops/import_pi_models.py）。
    """

    __tablename__ = "ai_providers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    base_url: Mapped[str] = mapped_column(String(500))
    api_key: Mapped[str] = mapped_column(EncryptedText(), default="")
    pricing: Mapped[str] = mapped_column(Text, default="{}")
    # chat | responses
    api_style: Mapped[str] = mapped_column(String(20), default="chat")
    # JSON 数组：这家能用的模型名（只做下拉选项和校验提示，不限制填别的）。
    models: Mapped[str] = mapped_column(Text, default="[]")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    # 走不走 INFOHUB_HTTP_PROXY。国内直连的网关（deepseek 官方、硅基流动）走代理反而不通。
    use_proxy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AIUsage(Base):
    """每一次模型调用的用量（M4）。按用户、按用途记账：成员额度、成本面板都从这里算。"""

    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(primary_key=True)
    cost_usd: Mapped[float | None] = mapped_column(Float, default=None)
    # 日报 report / 摘要 summary / 痛点 pain / 挑选 pick / 写文章 article ……
    purpose: Mapped[str] = mapped_column(String(40), index=True)
    model: Mapped[str] = mapped_column(String(160))
    owner_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    requests: Mapped[int] = mapped_column(Integer, default=1)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    seconds: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class AIJob(Base):
    """交给「外部 Agent」做的一次模型调用（2026-12-06）。

    供应商 api_style=external 时，run_agent 不发 HTTP，而是在这里建一行，等用户自己机器上的
    执行器（Codex / Claude Code，scripts/agent-runner/infohub_agent.py）来领、跑完回传。
    assignee_id 是谁的执行器能领：空 = 全站任务，只给管理员的执行器；有值 = 只给这个用户自己的执行器。
    owner_id 是谁触发的（记用量用）。
    """

    __tablename__ = "ai_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    assignee_id: Mapped[int | None] = mapped_column(Integer, default=None, index=True)
    purpose: Mapped[str] = mapped_column(String(40))
    runner_kind: Mapped[str] = mapped_column(String(20), default="any")
    instructions: Mapped[str] = mapped_column(Text, default="")
    prompt: Mapped[str] = mapped_column(Text, default="")
    output_schema: Mapped[str | None] = mapped_column(Text, default=None)
    # pending → running → done / failed / expired
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    result: Mapped[str | None] = mapped_column(Text, default=None)
    error: Mapped[str] = mapped_column(Text, default="")
    runner_name: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class AIRunner(Base):
    """在线的外部 Agent 执行器：每次来领任务都刷新 last_seen。一个用户可以有几台。"""

    __tablename__ = "ai_runners"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_ai_runners_user_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(80))
    kinds: Mapped[str] = mapped_column(String(80), default="any")
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PluginState(Base):
    """插件开关（2026-12-06，app/plugins）：启用、对外开放（API 令牌 / MCP 能不能碰）、配置。

    内置插件的名字、页面、接口写在代码里（app/plugins/*.py），这里只存开关；没有这一行 = 用插件的默认值。
    custom=True 是管理员在网页上建的「数据插件」：一个 HTML 页面 + 通用的数据条目和触发请求，没有后端代码。
    """

    __tablename__ = "plugins"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    exposed: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[str] = mapped_column(Text, default="{}")
    custom: Mapped[bool] = mapped_column(Boolean, default=False)
    name: Mapped[str] = mapped_column(String(60), default="")
    description: Mapped[str] = mapped_column(String(300), default="")
    icon: Mapped[str] = mapped_column(String(16), default="")
    level: Mapped[str] = mapped_column(String(10), default="admin")
    html: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PluginItem(Base):
    """插件的数据条目：外部工具推进来、页面拿去展示、MCP 读出去。同一插件里 key 唯一（重复推送 = 更新）。"""

    __tablename__ = "plugin_items"
    __table_args__ = (UniqueConstraint("plugin_id", "key", name="uq_plugin_items_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    plugin_id: Mapped[str] = mapped_column(String(40), index=True)
    key: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(300), default="")
    data: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PluginRequest(Base):
    """插件页面上点「触发」→ 一条请求，外部工具来领、做完回传结果。pending → running → done / failed。"""

    __tablename__ = "plugin_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    plugin_id: Mapped[str] = mapped_column(String(40), index=True)
    action: Mapped[str] = mapped_column(String(60), default="run")
    payload: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    result: Mapped[str] = mapped_column(Text, default="")
    requested_by: Mapped[int | None] = mapped_column(Integer, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class PublishLog(Base):
    """一次发布尝试（M7，2026-10-10）：哪条内容、发到哪个号、成没成、平台上的地址。

    发布队列靠它控节奏（同一个号两次至少隔多久、每天最多几条），也是事后查账的底单。
    """

    __tablename__ = "publish_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(Integer, index=True)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    platform: Mapped[str] = mapped_column(String(20))
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    url: Mapped[str] = mapped_column(String(1000), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    seconds: Mapped[int] = mapped_column(Integer, default=0)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class BuddyReceipt(Base):
    """Atomic dispatch receipts: transport retries cannot create duplicate upstream posts."""
    __tablename__ = "buddy_receipts"
    request_key: Mapped[str] = mapped_column(String(100), primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    response_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ToolTopic(Base):
    """热点工具选题（tool-scout 每天提出、在运营日报里挑、挑中后本机定时生成）。

    status: proposed（候选）→ selected（选中待做）→ building → published / failed；skipped 是看过不做。
    payload 是选题方案原文（JSON），result 是生成结果（工具地址等）。见 services/tool_topics.py。
    """
    __tablename__ = "tool_topics"
    __table_args__ = (UniqueConstraint("day", "slug", name="uq_tool_topics_day_slug"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    slug: Mapped[str] = mapped_column(String(48))
    rank: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(120), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="proposed", index=True)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    result_json: Mapped[str | None] = mapped_column(Text, default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    selected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ChangeReview(Base):
    """自动修复的修改验收（2026-12-12）：每个发布版本里的每个 issue 一行，主人在「运营日报」里看效果、点验收。

    status: pending（待验收）→ accepted（已验收）/ rejected（打回，note 是意见）；同一个 issue 出了新版本，
    旧的 pending 变 superseded。synced_at 是自动修复流程把结论同步回 GitHub 的时间（关 issue / 按意见返工）。
    见 services/change_reports.py。
    """
    __tablename__ = "change_reviews"
    __table_args__ = (UniqueConstraint("release", "issue", name="uq_change_reviews_release_issue"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    release: Mapped[str] = mapped_column(String(40), index=True)
    issue: Mapped[int] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class EntryNote(Base):
    """阅读器里的划线高亮与批注笔记（2026-12-06）。按用户隔离，归入「收藏 → 我的笔记」视图。"""

    __tablename__ = "entry_notes"
    __table_args__ = (
        Index("ix_entry_notes_user_entry", "user_id", "entry_id"),
        Index("ix_entry_notes_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), index=True)
    quote: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, default="")
    # yellow | green | blue | pink | purple
    color: Mapped[str] = mapped_column(String(20), default="yellow")
    # translation | original | both | ai
    reading_mode: Mapped[str] = mapped_column(String(20), default="translation")
    context_prefix: Mapped[str] = mapped_column(String(120), default="")
    context_suffix: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class FolderDigest(Base):
    """单个分组（文件夹）的 AI 每日日报（2026-12-06）。

    在分组的「…」菜单开启后每天定时生成，也可手动一键立即生成；在分组文章列表顶部高亮展示。
    """

    __tablename__ = "folder_digests"
    __table_args__ = (
        UniqueConstraint("folder_id", "digest_date", name="uq_folder_digest_folder_date"),
        Index("ix_folder_digests_user_date", "user_id", "digest_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    folder_id: Mapped[int] = mapped_column(ForeignKey("folders.id", ondelete="CASCADE"), index=True)
    digest_date: Mapped[date] = mapped_column(Date, index=True)
    # pending | running | ready | failed
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    headline: Mapped[str | None] = mapped_column(String(300), default=None)
    summary: Mapped[str | None] = mapped_column(Text, default=None)
    # JSON：{headline, overview, highlights: [{title, summary, entry_id, source, url}], trends: [], takeaways: []}
    payload: Mapped[str | None] = mapped_column(Text, default=None)
    entry_count: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(160), default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
