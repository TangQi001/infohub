from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from .config import settings
from .models import Base

engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# Any constant; it only has to be the same in every container.
_SCHEMA_LOCK_KEY = 8_310_2026


def init_db() -> None:
    """Create tables if they do not exist.

    Deliberately no migration tool: the schema is small and this keeps
    `docker compose up` a genuine one-liner. Swap in Alembic if it ever grows.

    The advisory lock matters: api and worker start at the same moment and both
    call this. Without it they race inside create_all and the loser dies with
    "type ... already exists", because CREATE TABLE IF NOT EXISTS still races on
    the enum types it creates first.
    """
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _SCHEMA_LOCK_KEY})
        _widen_columns(conn)
        Base.metadata.create_all(conn)
        _add_missing_columns(conn)
        _encrypt_secrets(conn)


# create_all() creates missing *tables*, never missing *columns*, so a column
# added to a model after first deployment would silently never exist. These are
# additive and idempotent; anything that needs a real migration (renames, type
# changes, backfills) is the point at which to bring in Alembic.
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("entries", "ai_page_prompt", "TEXT"),
    ("feeds", "ai_page_enabled", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("feeds", "ai_page_prompt", "TEXT"),
    ("entries", "ai_page_json", "TEXT"),
    ("entries", "ai_page_status", "VARCHAR(20)"),
    ("entries", "ai_page_error", "TEXT"),
    ("entries", "ai_page_source_hash", "VARCHAR(64)"),
    ("entries", "ai_page_model", "VARCHAR(300)"),
    ("entries", "ai_page_generated_at", "TIMESTAMP WITH TIME ZONE"),
    ("entries", "ai_page_attempted_at", "TIMESTAMP WITH TIME ZONE"),
    ("entries", "ai_page_retry_at", "TIMESTAMP WITH TIME ZONE"),
    ("entries", "ai_page_attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("entries", "ai_page_priority", "INTEGER NOT NULL DEFAULT 0"),
    ("entries", "page_content_html", "TEXT"),
    ("entries", "page_content_text", "TEXT"),
    ("entries", "page_status", "VARCHAR(20)"),
    ("entries", "page_error", "TEXT"),
    ("entries", "page_final_url", "VARCHAR(2000)"),
    ("entries", "page_method", "VARCHAR(80)"),
    ("entries", "page_fetched_at", "TIMESTAMP WITH TIME ZONE"),
    ("entries", "page_attempted_at", "TIMESTAMP WITH TIME ZONE"),
    ("entries", "page_retry_at", "TIMESTAMP WITH TIME ZONE"),
    ("entries", "page_attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("entries", "page_priority", "INTEGER NOT NULL DEFAULT 0"),
    ("ai_providers", "pricing", "TEXT NOT NULL DEFAULT '{}'"),
    ("ai_usage", "cost_usd", "DOUBLE PRECISION"),
    ("video_pipelines", "owner_id", "INTEGER"),
    ("create_tasks", "lease_at", "TIMESTAMP WITH TIME ZONE"),
    ("entries", "title_translated", "VARCHAR(900)"),
    ("entries", "translation_source_chars", "INTEGER"),
    ("entries", "translation_target_lang", "VARCHAR(40)"),
    ("entries", "translated_at", "TIMESTAMP WITH TIME ZONE"),
    ("feeds", "cursor", "VARCHAR(200)"),
    ("entries", "pain_score", "INTEGER"),
    ("entries", "pain_json", "TEXT"),
    ("entries", "pain_at", "TIMESTAMP WITH TIME ZONE"),
    ("feeds", "sort_order", "INTEGER NOT NULL DEFAULT 0"),
    ("feeds", "pain_scan", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("create_tasks", "attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("create_tasks", "origin", "VARCHAR(20)"),
    ("feeds", "is_favorite", "BOOLEAN NOT NULL DEFAULT FALSE"),
    # 节点式视频管线（2026-10-05，docs/flows.md）。
    ("video_pipelines", "graph", "TEXT"),
    ("video_pipelines", "last_fired", "TEXT"),
    ("create_tasks", "pipeline_id", "INTEGER"),
    ("create_tasks", "options", "TEXT"),
    # 图文发布（2026-10-09）
    ("article_posts", "ai_generated", "BOOLEAN NOT NULL DEFAULT FALSE"),
    # 多用户（2026-10-09）：谁排的任务。老任务留 NULL，算管理员的。
    ("create_tasks", "owner_id", "INTEGER"),
    # 稿件台进数据库（M6，2026-10-09）。
    ("create_tasks", "script", "TEXT"),
    ("create_tasks", "meta", "TEXT"),
    ("create_tasks", "review_status", "VARCHAR(20)"),
    ("create_tasks", "reviewed_at", "TIMESTAMP WITH TIME ZONE"),
    ("create_tasks", "reviewed_by", "INTEGER"),
    ("create_tasks", "publish_targets", "TEXT"),
    ("create_tasks", "publish_status", "VARCHAR(20)"),
    ("create_tasks", "publish_results", "TEXT"),
    ("create_tasks", "published_at", "TIMESTAMP WITH TIME ZONE"),
    # 浏览器会话 + 按用户的平台账号（M2，2026-10-10）。
    ("social_accounts", "owner_id", "INTEGER"),
    ("social_accounts", "session_enc", "TEXT"),
    ("social_accounts", "session_at", "TIMESTAMP WITH TIME ZONE"),
    # 信息渠道的自建模块（2026-12-03）。
    ("feeds", "module_id", "INTEGER"),
    # 多用户（2026-12-05）：分组、模块归各自的人；用户可留邮箱。
    ("folders", "owner_id", "INTEGER"),
    ("channel_modules", "owner_id", "INTEGER"),
    ("users", "email", "VARCHAR(200)"),
    # 账号连接（2026-12-05）：用途、登录状态、最近一次检查。
    ("social_accounts", "purpose", "VARCHAR(10) NOT NULL DEFAULT 'publish'"),
    ("social_accounts", "status", "VARCHAR(10)"),
    ("social_accounts", "last_checked_at", "TIMESTAMP WITH TIME ZONE"),
    ("social_accounts", "last_error", "TEXT NOT NULL DEFAULT ''"),
    # 文件夹 AI 每日日报（2026-12-06）。
    ("folders", "daily_digest_enabled", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("folders", "daily_digest_hour", "INTEGER NOT NULL DEFAULT 8"),
)


def _add_missing_columns(conn) -> None:
    for table, column, ddl in _ADDED_COLUMNS:
        conn.execute(text(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS "{column}" {ddl}'))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_entries_page_queue ON entries (page_status, page_priority, page_retry_at) WHERE page_status IS NOT NULL"))
    # 2026-11-24：ai_pages 的队列每分钟查一次 ai_page_status，没有索引时每次全表扫 entries（160MB，~32ms，
    # 一周一万多次，还把缓存挤掉）；后台翻译按 published_at 倒序找 translated_at 为空的行，积压清空后
    # 同样会退化成整表扫。两条都是只覆盖少数行的部分索引，几乎不占空间。
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_entries_ai_page_queue ON entries (ai_page_status, ai_page_retry_at) "
                      "WHERE ai_page_status IN ('pending', 'failed', 'running')"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_feeds_module_id ON feeds (module_id)"))
    # 多用户（2026-12-05）：分组名、模块名改成「同一个人里唯一」。老的全站唯一约束删掉。
    conn.execute(text("ALTER TABLE folders DROP CONSTRAINT IF EXISTS folders_name_key"))
    conn.execute(text("ALTER TABLE channel_modules DROP CONSTRAINT IF EXISTS channel_modules_name_key"))
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_folder_owner_name ON folders (owner_id, name)"))
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_channel_module_owner_name ON channel_modules (owner_id, name)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_folders_owner_id ON folders (owner_id)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_channel_modules_owner_id ON channel_modules (owner_id)"))
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_entries_untranslated ON entries (published_at) WHERE translated_at IS NULL"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_video_pipelines_owner_id ON video_pipelines (owner_id)"))
    _social_accounts_purpose(conn)
    # create_all() does not add indexes to a table that already exists either.
    conn.execute(
        text('CREATE INDEX IF NOT EXISTS ix_entries_pain_score ON entries ("pain_score")')
    )
    conn.execute(text('CREATE INDEX IF NOT EXISTS ix_feeds_pain_scan ON feeds ("pain_scan")'))
    conn.execute(
        text('CREATE INDEX IF NOT EXISTS ix_create_tasks_pipeline_id ON create_tasks ("pipeline_id")')
    )
    conn.execute(
        text('CREATE INDEX IF NOT EXISTS ix_create_tasks_owner_id ON create_tasks ("owner_id")')
    )
    conn.execute(
        text('CREATE INDEX IF NOT EXISTS ix_create_tasks_review_status ON create_tasks ("review_status")')
    )
    conn.execute(
        text('CREATE INDEX IF NOT EXISTS ix_create_tasks_publish_status ON create_tasks ("publish_status")')
    )


def _social_accounts_purpose(conn) -> None:
    """账号连接（2026-12-05）：回填用途和状态，唯一性改成每人每种用途。幂等，每次启动都跑。

    - X 号、标识 radar 的搜索号 → collect（接口不许建这两种发布号，所以反复跑不会误伤）；
    - status 为空的老行按 logged_in / 有没有登录态补；last_checked_at 抄 checked_at；
    - 老的全站唯一约束 uq_social_account（platform, key）删掉，补建 uq_social_account_owner。
      新约束比老的宽，回填完不可能撞。
    """
    conn.execute(text("UPDATE social_accounts SET purpose = 'collect' "
                      "WHERE purpose <> 'collect' AND (platform = 'x' OR key = 'radar')"))
    conn.execute(text(
        "UPDATE social_accounts SET status = CASE "
        "WHEN session_enc IS NULL THEN 'never' WHEN logged_in IS TRUE THEN 'connected' "
        "WHEN logged_in IS FALSE THEN 'expired' ELSE 'unknown' END, "
        "last_checked_at = COALESCE(last_checked_at, checked_at), "
        "last_error = CASE WHEN logged_in IS FALSE THEN COALESCE(detail, '') ELSE last_error END "
        "WHERE status IS NULL"
    ))
    conn.execute(text("ALTER TABLE social_accounts DROP CONSTRAINT IF EXISTS uq_social_account"))
    conn.execute(text("DROP INDEX IF EXISTS uq_social_account"))
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_social_account_owner "
                      "ON social_accounts (coalesce(owner_id, 0), platform, purpose, key)"))


# Widening an existing column, unlike adding one, has to happen *before*
# create_all: feeds.kind was sized VARCHAR(15) off the longest enum member at
# the time ("github_trending"). SQLAlchemy never resizes it, so the first insert
# of a longer kind would fail on a value too long for type character varying(15)
# -- a data error at collection time, from a schema change nobody made.
_WIDENED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("feeds", "kind", "VARCHAR(30)"),
    ("daily_reports", "status", "VARCHAR(20)"),
    ("create_tasks", "status", "VARCHAR(20)"),
)


def _widen_columns(conn) -> None:
    for table, column, ddl in _WIDENED_COLUMNS:
        conn.execute(
            text(
                f"DO $$ BEGIN "
                f"IF EXISTS (SELECT 1 FROM information_schema.columns "
                f"WHERE table_name = '{table}' AND column_name = '{column}') THEN "
                f'ALTER TABLE {table} ALTER COLUMN "{column}" TYPE {ddl}; '
                f"END IF; END $$;"
            )
        )


@contextmanager
def session_scope() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _encrypt_secrets(conn) -> None:
    """Idempotent backfill under the schema advisory lock. Never log values."""
    from .services.secret_values import protect, PREFIX
    from .services.runtime_settings import EDITABLE
    for row in conn.execute(text("SELECT id, api_key FROM ai_providers")).mappings():
        raw = row["api_key"]
        if raw and not raw.startswith(PREFIX):
            conn.execute(text("UPDATE ai_providers SET api_key=:v WHERE id=:id"),
                         {"v": protect(raw), "id": row["id"]})
    keys = {f.key for f in EDITABLE if f.kind == "secret"} | {"ai_api_key"}
    for row in conn.execute(text("SELECT key, value FROM app_settings")).mappings():
        raw = row["value"]
        if row["key"] in keys and raw and not raw.startswith(PREFIX):
            conn.execute(text("UPDATE app_settings SET value=:v WHERE key=:key"),
                         {"v": protect(raw), "key": row["key"]})
