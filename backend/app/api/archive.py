"""文章存档的接口（2026-10-03）：看统计、翻列表、读一篇、取图、手动存一轮、重训字典。

存的活在 services/archive.py；worker 每 30 分钟自己存一轮，这里的「现在存一轮」只是不想等。
固定路径（/stats、/blob/…、/run、/retrain）必须写在 /{doc_id} 前面，不然 "stats" 会被当成 id 去解析。
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, defer

from ..config import settings
from ..db import get_db, session_scope
from ..models import ArchiveBlob, ArchiveDoc
from ..services import archive, intelligence_store
from .auth import require_admin

router = APIRouter(prefix="/archive")

_SHA = re.compile(r"^[0-9a-f]{64}$")


def _repository_path(repository_id: str):
    if repository_id != "telegram":
        raise HTTPException(404, "没有这个存储库")
    return settings.data_dir / "intelligence" / "telegram.sqlite3"


@router.get("/repositories", dependencies=[Depends(require_admin)])
def repositories() -> list[dict]:
    return [intelligence_store.overview(_repository_path("telegram"))]


@router.get("/repositories/{repository_id}/items", dependencies=[Depends(require_admin)])
def repository_items(
    repository_id: str,
    category: str | None = Query(None, pattern="^(relay|news|deal|report)$"),
    q: str | None = Query(None, max_length=150),
    source: str | None = Query(None, max_length=160),
    days: int | None = Query(None, ge=1, le=3650),
    before: int | None = Query(None, ge=1),
    limit: int = Query(20, ge=1, le=100),
) -> dict:
    return intelligence_store.search(
        _repository_path(repository_id), category=category, query=q, source=source,
        days=days, before=before, limit=limit,
    )


@router.get("/stats")
def archive_stats(db: Session = Depends(get_db)) -> dict:
    return archive.stats(db)


@router.get("/blob/{sha256}", name="archive_blob")
def archive_blob(sha256: str, db: Session = Depends(get_db)) -> Response:
    if not _SHA.match(sha256):
        raise HTTPException(400, "不是 sha256")
    blob = db.get(ArchiveBlob, sha256)
    if blob is None:
        raise HTTPException(404, "没有这张图")
    return Response(
        content=bytes(blob.data),
        media_type=blob.mime,
        headers={
            # 按内容寻址，同一个地址的内容永远不变。
            "Cache-Control": "public, max-age=31536000, immutable",
            # 图是从网上抓来的文件，万一是 SVG 之类能带脚本的东西，也不让它在本站执行。
            "Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/run")
def archive_run() -> dict:
    """网页上的「现在存一轮」。预算比 worker 的短：请求不该挂太久，没存完的下一轮接着存。"""
    return archive.run_pass(session_scope, budget_seconds=20.0).as_dict()


@router.post("/retrain")
def archive_retrain(kind: str = Query(..., pattern="^(entry|web)$")) -> dict:
    """重训这一类的字典，并把这一类全部用新字典重压（变小才换）。一般用不着：字典是第一次自动训的。"""
    return archive.retrain(session_scope, kind)


def _meta(doc: ArchiveDoc) -> dict:
    images = json.loads(doc.images) if doc.images else {}
    return {
        "id": doc.id,
        "kind": doc.kind,
        "ref": doc.ref,
        "title": doc.title,
        "url": doc.url,
        "source": doc.source,
        "author": doc.author,
        "published_at": doc.published_at.isoformat() if doc.published_at else None,
        "archived_at": doc.archived_at.isoformat() if doc.archived_at else None,
        "fmt": doc.fmt,
        "raw_size": doc.raw_size,
        "stored_size": doc.stored_size,
        "image_count": len(images),
    }


@router.get("")
def archive_list(
    kind: str | None = Query(None, pattern="^(entry|web)$"),
    q: str | None = None,
    before: datetime | None = None,
    before_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    """只给元数据，不解压正文。

    翻页用上一页给的 next_before + next_before_id：热榜一类一批条目常常是同一个时间戳，
    只按时间切页会把同一秒的后半批跳过去，所以再带上 id 当第二个键。
    """
    stmt = select(ArchiveDoc).where(ArchiveDoc.published_at.is_not(None))
    if kind:
        stmt = stmt.where(ArchiveDoc.kind == kind)
    if q and q.strip():
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(ArchiveDoc.title.ilike(like, escape="\\"))
    if before is not None:
        if before_id is not None:
            stmt = stmt.where(
                or_(
                    ArchiveDoc.published_at < before,
                    and_(ArchiveDoc.published_at == before, ArchiveDoc.id < before_id),
                )
            )
        else:
            stmt = stmt.where(ArchiveDoc.published_at < before)
    # body 是压缩正文，列表用不着，别把它从库里读出来。
    stmt = stmt.options(defer(ArchiveDoc.body)).order_by(ArchiveDoc.published_at.desc(), ArchiveDoc.id.desc()).limit(limit)
    docs = db.execute(stmt).scalars().all()
    items = [_meta(d) for d in docs]
    return {
        "items": items,
        "next_before": items[-1]["published_at"] if len(items) == limit else None,
        "next_before_id": items[-1]["id"] if len(items) == limit else None,
    }


@router.get("/{doc_id}")
def archive_get(doc_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    doc = db.get(ArchiveDoc, doc_id)
    if doc is None:
        raise HTTPException(404, "存档里没有这篇")
    body = archive.doc_body(db, doc).decode("utf-8", errors="replace")
    images = json.loads(doc.images) if doc.images else {}
    return {
        **_meta(doc),
        "body": body,
        "dict_id": doc.dict_id,
        # Markdown 里原样写的路径 → 图的地址（按 sha256 寻址，挂在哪个前缀下由 url_for 算）。
        "images": {
            path: {"sha256": sha, "url": request.url_for("archive_blob", sha256=sha).path}
            for path, sha in images.items()
        },
    }
