"""文件夹 AI 每日日报接口（2026-12-06）。"""
from __future__ import annotations

import json
from datetime import date, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Folder, FolderDigest
from ..services import folder_digests as svc
from ..services import llm, reports, runtime_settings, tenancy

router = APIRouter(tags=["folder-digests"])


class FolderDigestOut(BaseModel):
    id: int
    folder_id: int
    folder_name: str
    digest_date: date
    status: str
    headline: str | None = None
    summary: str | None = None
    payload: dict | None = None
    entry_count: int = 0
    model: str | None = None
    error: str | None = None
    created_at: datetime
    generated_at: datetime | None = None


def _loads(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except ValueError:
        return None


def _out(row: FolderDigest, folder: Folder | None) -> FolderDigestOut:
    return FolderDigestOut(
        id=row.id,
        folder_id=row.folder_id,
        folder_name=folder.name if folder else "",
        digest_date=row.digest_date,
        status=row.status,
        headline=row.headline,
        summary=row.summary,
        payload=_loads(row.payload),
        entry_count=row.entry_count or 0,
        model=row.model,
        error=row.error,
        created_at=row.created_at,
        generated_at=row.generated_at,
    )


def _my_folder(db: Session, uid: int, folder_id: int) -> Folder:
    folder = db.get(Folder, folder_id)
    if folder is None or folder.owner_id != uid:
        raise HTTPException(404, "没有这个分组")
    return folder


@router.get("/folder-digests", response_model=list[FolderDigestOut], summary="列出文件夹 AI 每日日报")
def list_folder_digests(
    request: Request,
    db: Session = Depends(get_db),
    folder_id: int | None = Query(default=None, ge=1),
    folder: str | None = None,
    limit: int = Query(default=14, ge=1, le=60),
) -> list[FolderDigestOut]:
    uid = tenancy.uid_of(request, db)
    stmt = (
        select(FolderDigest, Folder)
        .join(Folder, Folder.id == FolderDigest.folder_id)
        .where(FolderDigest.user_id == uid)
    )
    if folder_id is not None:
        stmt = stmt.where(FolderDigest.folder_id == folder_id)
    if folder is not None:
        stmt = stmt.where(Folder.name == folder)
    rows = db.execute(
        stmt.order_by(FolderDigest.digest_date.desc(), FolderDigest.id.desc()).limit(limit)
    ).all()
    return [_out(d, f) for d, f in rows]


@router.get("/folders/{folder_id}/digests", response_model=list[FolderDigestOut], summary="获取指定分组的 AI 每日日报列表")
def list_one_folder_digests(
    folder_id: int,
    request: Request,
    db: Session = Depends(get_db),
    limit: int = Query(default=14, ge=1, le=60),
) -> list[FolderDigestOut]:
    uid = tenancy.uid_of(request, db)
    folder = _my_folder(db, uid, folder_id)
    rows = db.execute(
        select(FolderDigest)
        .where(FolderDigest.folder_id == folder.id, FolderDigest.user_id == uid)
        .order_by(FolderDigest.digest_date.desc(), FolderDigest.id.desc())
        .limit(limit)
    ).scalars()
    return [_out(d, folder) for d in rows]


@router.get("/folder-digests/{digest_id}", response_model=FolderDigestOut, summary="获取单篇文件夹 AI 日报详情")
def get_folder_digest(digest_id: int, request: Request, db: Session = Depends(get_db)) -> FolderDigestOut:
    uid = tenancy.uid_of(request, db)
    row = db.get(FolderDigest, digest_id)
    if row is None or row.user_id != uid:
        raise HTTPException(404, "没有这篇分组日报")
    return _out(row, db.get(Folder, row.folder_id))


class GenerateDigestIn(BaseModel):
    digest_date: date | None = None


@router.post(
    "/folders/{folder_id}/digests/generate",
    response_model=FolderDigestOut,
    status_code=202,
    summary="立即生成指定分组的 AI 每日日报",
)
def generate_folder_digest(
    folder_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    payload: GenerateDigestIn | None = None,
    db: Session = Depends(get_db),
) -> FolderDigestOut:
    uid = tenancy.uid_of(request, db)
    folder = _my_folder(db, uid, folder_id)
    conf = runtime_settings.load(db, fresh=True)
    key = svc._model_key(conf)
    if not llm.available(conf, key, db=db):
        raise HTTPException(503, "还没有配置可用的 AI 模型（设置 → 模型与引擎 / AI 供应商）")
    tz = reports.get_tz(str(conf.get("report_timezone") or ""))
    target_day = (payload.digest_date if payload and payload.digest_date else reports.today_in(tz))

    row = db.execute(
        select(FolderDigest).where(
            FolderDigest.folder_id == folder.id,
            FolderDigest.digest_date == target_day,
        )
    ).scalar_one_or_none()
    if row is None:
        row = FolderDigest(
            user_id=uid,
            folder_id=folder.id,
            digest_date=target_day,
            status="running",
        )
        db.add(row)
    else:
        row.status = "running"
        row.error = None
    db.commit()
    db.refresh(row)

    background_tasks.add_task(svc.generate_digest_sync, row.id)
    return _out(row, folder)


@router.delete("/folder-digests/{digest_id}", status_code=204, summary="删除一篇文件夹 AI 日报")
def delete_folder_digest(digest_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    uid = tenancy.uid_of(request, db)
    row = db.get(FolderDigest, digest_id)
    if row is None or row.user_id != uid:
        raise HTTPException(404, "没有这篇分组日报")
    db.delete(row)
    db.commit()
    return Response(status_code=204)
