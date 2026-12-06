"""热点工具选题看板的接口（运营日报里的「热点工具选题」）。只给管理员，见 services/tool_topics.py。"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Entry
from ..services import tool_topics

router = APIRouter(prefix="/tool-topics", tags=["tool-topics"])


@router.get("")
def get_board(day: date | None = None, entry_id: int | None = None, db: Session = Depends(get_db)):
    if entry_id is not None:
        entry = db.get(Entry, entry_id)
        day = tool_topics.day_of_entry(entry) if entry else None
        if day is None:
            raise HTTPException(404, "这篇不是热点工具选题")
    return tool_topics.board(db, day)


class ActionIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


@router.post("/{topic_id}/{action}")
def post_action(topic_id: int, action: str, body: ActionIn, db: Session = Depends(get_db)):
    if action not in tool_topics.TRANSITIONS:
        raise HTTPException(404, "没有这个操作")
    try:
        topic = tool_topics.act(db, topic_id, action, body.note)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return topic
