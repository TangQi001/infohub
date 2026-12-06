"""Local intelligence repositories, independent of the reader's subscriptions."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

CATEGORIES = ("relay", "news", "deal", "report")
SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, source TEXT NOT NULL,
    text TEXT NOT NULL, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_at ON messages(at, id);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, category TEXT NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS items_category ON items(category, id);
CREATE TABLE IF NOT EXISTS evidence (
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    url TEXT NOT NULL, source TEXT NOT NULL,
    PRIMARY KEY(item_id, url)
);
CREATE INDEX IF NOT EXISTS evidence_source ON evidence(source, item_id);
CREATE TABLE IF NOT EXISTS runtime (
    service TEXT PRIMARY KEY, ram_bytes INTEGER NOT NULL, observed_at TEXT NOT NULL
);
"""


def timestamp(value: datetime | str | None = None) -> str:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def since_days(days: int) -> str:
    return timestamp(datetime.now(timezone.utc) - timedelta(days=days))


@contextmanager
def connect(path: Path, *, write: bool = False):
    if write:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        db = sqlite3.connect(path, timeout=8)
    else:
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=8)
    db.row_factory = sqlite3.Row
    try:
        if write:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(SCHEMA)
        yield db
    finally:
        db.close()


def save_messages(db, rows) -> int:
    changes = db.total_changes
    with db:
        db.executemany("INSERT OR IGNORE INTO messages(url, source, text, at) VALUES (?,?,?,?)", (
            (row["url"], row["source"], row["text"], timestamp(row["at"])) for row in rows
        ))
    return db.total_changes - changes


def recent_messages(db, since: str, limit: int = 600) -> list[dict]:
    return [dict(row) for row in db.execute(
        "SELECT id, url, source, text, at FROM messages WHERE at >= ? ORDER BY at DESC, id DESC LIMIT ?",
        (since, limit),
    )]


def save_items(db, rows) -> None:
    with db:
        for row in rows:
            item_id = db.execute(
                "INSERT INTO items(key,category,title,body,at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET body=excluded.body RETURNING id",
                (row["key"], row["category"], row["title"], row["body"], timestamp(row["at"])),
            ).fetchone()[0]
            db.executemany("INSERT OR IGNORE INTO evidence VALUES (?,?,?)", (
                (item_id, source["url"], source["source"]) for source in row.get("evidence", ())
            ))


def sample_ram(db, service: str, ram_bytes: int) -> None:
    with db:
        db.execute("INSERT OR REPLACE INTO runtime VALUES (?,?,?)", (service, ram_bytes, timestamp()))


def prune_messages(db, days: int = 30) -> int:
    with db:
        return db.execute("DELETE FROM messages WHERE at < ?", (since_days(days),)).rowcount


def source_stats(db, days: int = 14) -> list[dict]:
    rows = db.execute("""
        WITH intake AS (
            SELECT source, count(*) AS messages FROM messages WHERE at >= ? GROUP BY source
        ), picked AS (
            SELECT raw.source, count(DISTINCT raw.url) AS selected FROM messages raw
            JOIN evidence proof ON proof.url=raw.url JOIN items item ON item.id=proof.item_id
            WHERE raw.at >= ? AND item.category != 'report' GROUP BY raw.source
        )
        SELECT intake.source, intake.messages, coalesce(picked.selected, 0) AS selected
        FROM intake LEFT JOIN picked ON picked.source=intake.source
        ORDER BY selected DESC, messages DESC, intake.source
    """, (since_days(days), since_days(days)))
    return [dict(row) for row in rows]


def overview(path: Path) -> dict:
    data = {"id": "telegram", "title": "Telegram AI 情报库", "entries": 0, "messages": 0,
            "disk_bytes": 0, "ram_bytes": None, "ram_at": None, "latest": None, "sources": []}
    if not path.is_file():
        return data
    for file in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            data["disk_bytes"] += file.stat().st_size
        except FileNotFoundError:
            pass
    with connect(path) as db:
        data["entries"], data["latest"] = db.execute("SELECT count(*), max(at) FROM items").fetchone()
        data["messages"] = db.execute("SELECT count(*) FROM messages").fetchone()[0]
        data["sources"] = source_stats(db)
        ram = db.execute("SELECT ram_bytes, observed_at FROM runtime WHERE service='collector'").fetchone()
        if ram and ram["observed_at"] >= timestamp(datetime.now(timezone.utc) - timedelta(minutes=3)):
            data["ram_bytes"], data["ram_at"] = ram
    return data


def search(path: Path, *, category=None, query=None, source=None, days=None, before=None, limit=30) -> dict:
    if not path.is_file():
        return {"items": [], "next_before": None}
    conditions, parameters = [], []
    if category:
        conditions.append("category=?")
        parameters.append(category)
    if query and query.strip():
        conditions.append("instr(lower(title || ' ' || body), lower(?)) > 0")
        parameters.append(query.strip())
    if source:
        conditions.append("EXISTS(SELECT 1 FROM evidence WHERE item_id=items.id AND source=?)")
        parameters.append(source)
    if days:
        conditions.append("at>=?")
        parameters.append(since_days(days))
    if before:
        conditions.append("id<?")
        parameters.append(before)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with connect(path) as db:
        rows = db.execute(
            "SELECT id, category, title, body, at FROM items" + where + " ORDER BY id DESC LIMIT ?",
            (*parameters, limit + 1),
        ).fetchall()
        items = []
        for row in rows[:limit]:
            proofs = db.execute("SELECT url, source FROM evidence WHERE item_id=? LIMIT 12", (row["id"],))
            items.append(dict(row, evidence=[dict(proof) for proof in proofs]))
    return {"items": items, "next_before": items[-1]["id"] if len(rows) > limit else None}
