"""OPML 导入 / 导出（services/opml.py）。

导入收两种请求体（镜像里没有 python-multipart，不收表单上传）：
* application/json：{"xml": "<opml>…"}
* text/xml、application/xml 或别的：整个请求体就是 OPML 文本
"""
from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..services import opml, tenancy

router = APIRouter(tags=["feeds"])


@router.post("/feeds/import/opml", summary="导入 OPML：分组变成分组，订阅源订上（不超过套餐上限）")
async def import_opml(request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)) -> dict:
    raw = await request.body()
    if len(raw) > opml.MAX_BYTES + 4096:
        raise HTTPException(413, "OPML 文件超过 2 MB")
    if "json" in request.headers.get("content-type", "").lower():
        try:
            payload = json.loads(raw or b"{}")
        except ValueError as exc:
            raise HTTPException(422, "请求体不是有效的 JSON") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("xml"), str):
            raise HTTPException(422, "需要 {\"xml\": \"OPML 文本\"}")
        raw = payload["xml"].encode("utf-8")
    if not raw.strip():
        raise HTTPException(422, "OPML 文件是空的")
    uid = tenancy.uid_of(request, db)
    try:
        result = opml.import_opml(db, uid, raw)
    except opml.OpmlError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    fresh = result.pop("feed_ids", [])
    if fresh:
        from .routes import initial_fetch_many
        background_tasks.add_task(initial_fetch_many, fresh)
    return result


@router.get("/feeds/export.opml", summary="导出我的订阅为 OPML（按分组）")
def export_opml(request: Request, db: Session = Depends(get_db)) -> Response:
    uid = tenancy.uid_of(request, db)
    user = db.get(User, uid)
    body = opml.export_opml(db, uid, user.username if user else "")
    return Response(body, media_type="text/x-opml; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="infohub-{date.today().isoformat()}.opml"',
    })
