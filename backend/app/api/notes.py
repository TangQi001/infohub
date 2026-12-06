"""阅读器划线高亮与笔记接口（2026-12-06）。

每个登录用户管理自己的笔记：在阅读器里选中正文即可高亮并写批注，
所有笔记同时汇总在「收藏 → 我的笔记」视图中，也可由 AI 助手 / MCP 工具直接读写。
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Entry, EntryNote, Feed, FeedKind, FeedSubscription
from ..services import tenancy

router = APIRouter(tags=["notes"])

NoteColor = Literal["yellow", "green", "blue", "pink", "purple"]
ReadingMode = Literal["translation", "original", "both", "ai"]


class NoteOut(BaseModel):
    id: int
    entry_id: int
    quote: str
    note: str
    color: str
    reading_mode: str
    context_prefix: str
    context_suffix: str
    created_at: datetime
    updated_at: datetime
    entry_title: str = ""
    entry_title_translated: str | None = None
    entry_url: str | None = None
    feed_id: int | None = None
    feed_title: str = ""
    feed_kind: FeedKind | None = None
    folder: str | None = None


class NoteCreate(BaseModel):
    quote: str = Field(min_length=1, max_length=8000)
    note: str = Field(default="", max_length=20000)
    color: NoteColor = "yellow"
    reading_mode: ReadingMode = "translation"
    context_prefix: str = Field(default="", max_length=120)
    context_suffix: str = Field(default="", max_length=120)


class NotePatch(BaseModel):
    note: str | None = Field(default=None, max_length=20000)
    color: NoteColor | None = None
    quote: str | None = Field(default=None, min_length=1, max_length=8000)


def _out(
    row: EntryNote,
    entry: Entry | None = None,
    feed: Feed | None = None,
    sub: FeedSubscription | None = None,
) -> NoteOut:
    return NoteOut(
        id=row.id,
        entry_id=row.entry_id,
        quote=row.quote,
        note=row.note or "",
        color=row.color or "yellow",
        reading_mode=row.reading_mode or "translation",
        context_prefix=row.context_prefix or "",
        context_suffix=row.context_suffix or "",
        created_at=row.created_at,
        updated_at=row.updated_at,
        entry_title=(entry.title if entry else ""),
        entry_title_translated=(entry.title_translated if entry else None),
        entry_url=(entry.url if entry else None),
        feed_id=(entry.feed_id if entry else None),
        feed_title=((sub.title if sub and sub.title else feed.title) if feed else ""),
        feed_kind=(feed.kind if feed else None),
        folder=(sub.folder if sub else (feed.folder if feed else None)),
    )


def _note_query(uid: int):
    return (
        select(EntryNote, Entry, Feed, FeedSubscription)
        .join(Entry, Entry.id == EntryNote.entry_id)
        .join(Feed, Feed.id == Entry.feed_id)
        .outerjoin(
            FeedSubscription,
            (FeedSubscription.feed_id == Feed.id) & (FeedSubscription.user_id == uid),
        )
        .where(EntryNote.user_id == uid)
    )


def _ensure_entry_access(db: Session, uid: int, entry_id: int) -> tuple[Entry, Feed, FeedSubscription | None]:
    entry = db.get(Entry, entry_id)
    if entry is None:
        raise HTTPException(404, "没有这篇文章")
    sub = tenancy.get_sub(db, uid, entry.feed_id)
    if sub is None:
        raise HTTPException(404, "没有这篇文章")
    feed = db.get(Feed, entry.feed_id)
    if feed is None:
        raise HTTPException(404, "没有这篇文章")
    return entry, feed, sub


@router.get("/notes", response_model=list[NoteOut], summary="列出我的全部划线高亮与笔记")
def list_notes(
    request: Request,
    db: Session = Depends(get_db),
    entry_id: int | None = Query(default=None, ge=1),
    color: NoteColor | None = None,
    search: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[NoteOut]:
    uid = tenancy.uid_of(request, db)
    stmt = _note_query(uid)
    if entry_id is not None:
        stmt = stmt.where(EntryNote.entry_id == entry_id)
    if color is not None:
        stmt = stmt.where(EntryNote.color == color)
    if search and search.strip():
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pat = f"%{escaped}%"
        stmt = stmt.where(
            or_(
                EntryNote.quote.ilike(pat, escape="\\"),
                EntryNote.note.ilike(pat, escape="\\"),
                Entry.title.ilike(pat, escape="\\"),
                Entry.title_translated.ilike(pat, escape="\\"),
            )
        )
    rows = db.execute(stmt.order_by(EntryNote.created_at.desc(), EntryNote.id.desc()).offset(offset).limit(limit)).all()
    return [_out(n, e, f, s) for n, e, f, s in rows]


@router.get("/entries/{entry_id}/notes", response_model=list[NoteOut], summary="获取一篇文章的全部划线高亮与笔记")
def list_entry_notes(entry_id: int, request: Request, db: Session = Depends(get_db)) -> list[NoteOut]:
    uid = tenancy.uid_of(request, db)
    _ensure_entry_access(db, uid, entry_id)
    rows = db.execute(
        _note_query(uid)
        .where(EntryNote.entry_id == entry_id)
        .order_by(EntryNote.created_at.asc(), EntryNote.id.asc())
    ).all()
    return [_out(n, e, f, s) for n, e, f, s in rows]


@router.post("/entries/{entry_id}/notes", response_model=NoteOut, status_code=201, summary="给文章添加一条高亮或笔记")
def create_entry_note(
    entry_id: int,
    payload: NoteCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> NoteOut:
    uid = tenancy.uid_of(request, db)
    entry, feed, sub = _ensure_entry_access(db, uid, entry_id)
    quote = payload.quote.strip()
    if not quote:
        raise HTTPException(422, "高亮文本不能为空")
    row = EntryNote(
        user_id=uid,
        entry_id=entry.id,
        quote=quote,
        note=payload.note.strip(),
        color=payload.color,
        reading_mode=payload.reading_mode,
        context_prefix=payload.context_prefix[:120],
        context_suffix=payload.context_suffix[:120],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _out(row, entry, feed, sub)


@router.patch("/notes/{note_id}", response_model=NoteOut, summary="修改一条笔记的内容或高亮颜色")
def update_note(
    note_id: int,
    payload: NotePatch,
    request: Request,
    db: Session = Depends(get_db),
) -> NoteOut:
    uid = tenancy.uid_of(request, db)
    row = db.get(EntryNote, note_id)
    if row is None or row.user_id != uid:
        raise HTTPException(404, "没有这条笔记")
    if payload.note is not None:
        row.note = payload.note.strip()
    if payload.color is not None:
        row.color = payload.color
    if payload.quote is not None:
        q = payload.quote.strip()
        if not q:
            raise HTTPException(422, "高亮文本不能为空")
        row.quote = q
    db.commit()
    db.refresh(row)
    found = db.execute(_note_query(uid).where(EntryNote.id == row.id)).first()
    return _out(*found) if found else _out(row)


@router.delete("/notes/{note_id}", status_code=204, summary="删除一条高亮或笔记")
def delete_note(note_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    uid = tenancy.uid_of(request, db)
    row = db.get(EntryNote, note_id)
    if row is None or row.user_id != uid:
        raise HTTPException(404, "没有这条笔记")
    db.delete(row)
    db.commit()
    return Response(status_code=204)
