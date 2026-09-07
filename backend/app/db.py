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
        Base.metadata.create_all(conn)
        _add_missing_columns(conn)


# create_all() creates missing *tables*, never missing *columns*, so a column
# added to a model after first deployment would silently never exist. These are
# additive and idempotent; anything that needs a real migration (renames, type
# changes, backfills) is the point at which to bring in Alembic.
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("entries", "title_translated", "VARCHAR(900)"),
    ("entries", "translated_at", "TIMESTAMP WITH TIME ZONE"),
    ("feeds", "cursor", "VARCHAR(200)"),
)


def _add_missing_columns(conn) -> None:
    for table, column, ddl in _ADDED_COLUMNS:
        conn.execute(text(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS "{column}" {ddl}'))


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
