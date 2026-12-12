"""修改验收看板的接口（运营日报里的「修改报告」）。只给管理员，见 services/change_reports.py。

看板（board / accept / reject / undo）给网页用；ingest / decisions / synced 给自动修复流程用，
插件对外开放后可以用 API 令牌调（本机流程默认走 docker exec，不需要令牌）。
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Entry
from ..services import change_reports

router = APIRouter(prefix="/change-reports", tags=["change-reports"])


@router.get("")
def get_board(release: str | None = None, entry_id: int | None = None, db: Session = Depends(get_db)):
    if entry_id is not None:
        release = change_reports.release_of_entry(db.get(Entry, entry_id))
        if release is None:
            raise HTTPException(404, "这篇不是修改报告")
    return change_reports.board(db, release)


@router.post("/ingest")
def ingest(data: dict = Body(...), db: Session = Depends(get_db)):
    try:
        out = change_reports.ingest(db, data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return out


@router.get("/decisions")
def decisions(db: Session = Depends(get_db)):
    return change_reports.decisions(db)


@router.post("/{review_id}/synced")
def synced(review_id: int, db: Session = Depends(get_db)):
    try:
        out = change_reports.mark_synced(db, review_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return out


class ActionIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


@router.post("/{review_id}/{action}")
def post_action(review_id: int, action: str, body: ActionIn, db: Session = Depends(get_db)):
    if action not in change_reports.TRANSITIONS:
        raise HTTPException(404, "没有这个操作")
    try:
        out = change_reports.act(db, review_id, action, body.note)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return out
