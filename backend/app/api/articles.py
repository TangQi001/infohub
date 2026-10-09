"""图文发布的接口（2026-10-09）：把文章发到知乎、CSDN 这类图文平台。

- 建文章 = 记一行 article_posts + 排一个 ops 动作（article_publish）；宿主机助手领走去发，
  回来把每个平台的结果写到 /{id}/result。网页每几秒看一次状态。
- 草稿还是直接发布：建的时候带 mode，不带就按设置 article_publish_mode。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ArticlePost
from ..services import accounts as acc
from ..services import articles as svc
from ..services import runtime_settings

router = APIRouter(prefix="/articles")


def _get(db: Session, aid: int) -> ArticlePost:
    a = db.get(ArticlePost, aid)
    if a is None:
        raise HTTPException(404, "没有这篇文章")
    return a


@router.get("")
def list_articles(db: Session = Depends(get_db), limit: int = Query(default=50, ge=1, le=200)) -> dict:
    rows = db.execute(select(ArticlePost).order_by(ArticlePost.id.desc()).limit(limit)).scalars()
    conf = runtime_settings.load(db)
    return {
        "mode": str(conf.get("article_publish_mode") or "draft"),
        "default_tags": svc.split_tags(str(conf.get("article_default_tags") or "")),
        "platforms": [{"id": k, "label": v} for k, v in acc.ARTICLE_PLATFORMS.items()],
        "articles": [svc.out(a) for a in rows],
    }


class TargetIn(BaseModel):
    platform: str = Field(max_length=20)
    account: str | None = Field(default=None, max_length=32)  # 账号 key、default、ai；不填 = default


class ArticleIn(BaseModel):
    title: str = Field(default="", max_length=200)
    markdown: str = Field(max_length=400_000)
    tags: list[str] | str | None = None
    summary: str = Field(default="", max_length=2000)
    targets: list[TargetIn] = Field(min_length=1, max_length=10)
    mode: str | None = Field(default=None, pattern="^(draft|publish)$")
    ai_generated: bool = False  # 文章有 AI 参与：知乎发布时带上「包含 AI 辅助创作」声明


@router.post("", status_code=201)
def create_article(body: ArticleIn, db: Session = Depends(get_db)) -> dict:
    """手写 / 粘贴一篇。Markdown 里的图片要用网址（手写的文章没有素材目录）。"""
    try:
        a = svc.create(
            db, title=body.title, markdown=body.markdown, tags=body.tags, summary=body.summary,
            targets=[t.model_dump() for t in body.targets], mode=body.mode, origin="manual", ai_generated=body.ai_generated,
        )
    except svc.ArticleError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return svc.out(a)


@router.get("/{aid}")
def get_article(aid: int, db: Session = Depends(get_db)) -> dict:
    return svc.out(_get(db, aid), full=True)


@router.post("/{aid}/retry", status_code=202)
def retry_article(aid: int, mode: str | None = Query(default=None, pattern="^(draft|publish)$"), db: Session = Depends(get_db)) -> dict:
    """重发。草稿存成功的平台再发一次会在平台上多一份草稿——重发前看一眼结果。"""
    a = _get(db, aid)
    if a.status in ("pending", "running"):
        raise HTTPException(409, "这篇还在发")
    if mode:
        a.mode = mode
    svc.queue(db, a)
    db.commit()
    return svc.out(a)


@router.delete("/{aid}", status_code=204)
def delete_article(aid: int, db: Session = Depends(get_db)) -> Response:
    """只删这里的记录，平台上已经存下的草稿 / 发出的文章不动。"""
    a = _get(db, aid)
    if a.status == "running":
        raise HTTPException(409, "正在发，等它结束")
    db.delete(a)
    db.commit()
    return Response(status_code=204)


class ResultIn(BaseModel):
    results: list[dict] = Field(default_factory=list, max_length=20)
    detail: str = Field(default="", max_length=2000)
    running: bool = False


@router.post("/{aid}/result")
def set_result(aid: int, body: ResultIn, db: Session = Depends(get_db)) -> dict:
    """宿主机助手回写：running=true 表示开始发了，否则带上每个平台的结果。"""
    a = _get(db, aid)
    if body.running:
        a.status = "running"
    else:
        svc.record_result(a, results=body.results, detail=body.detail)
    db.commit()
    return svc.out(a)
