"""订阅源目录（2026-12-03）：搜索公开的 RSS 源和 RSSHub 路由，一键订阅进分组。

只读目录 + 一个「订阅」动作。订阅本身还是走 POST /api/feeds 的那套校验和首次抓取，
这里只负责把目录条目（尤其是 RSSHub 路由 + 参数）变成一个具体的 RSS 地址。
"""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Feed, FeedKind, FeedSubscription
from ..services import feed_catalog, runtime_settings, tenancy

router = APIRouter(prefix="/catalog", tags=["catalog"])


def _base(db: Session) -> str:
    return str(runtime_settings.load(db).get("rsshub_base_url") or feed_catalog.DEFAULT_RSSHUB)


def _subscribed(db: Session, request: Request) -> set[str]:
    """我订了的（不是全站有人订了的）。"""
    uid = tenancy.uid_of(request, db)
    urls = db.scalars(
        select(Feed.external_id).join(FeedSubscription, tenancy.sub_join(uid))
        .where(Feed.kind.in_((FeedKind.rss, FeedKind.website)))
    )
    return feed_catalog.subscribed_urls(list(urls))


@router.get("/feeds", summary="搜索订阅源目录（RSS、RSSHub 路由、中文博客等）")
def search_catalog(
    request: Request,
    q: str = Query(default="", max_length=200, description="关键词，空格分隔多个词，每个词都要命中"),
    tag: str | None = Query(default=None, max_length=60, description="只看带这个标签的，例如 AI、编程、中文"),
    lang: str | None = Query(default=None, max_length=8, description="zh / en"),
    type: str | None = Query(default=None, pattern="^(feed|rsshub)$", description="feed=直接 RSS；rsshub=RSSHub 路由"),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    db: Session = Depends(get_db),
) -> dict:
    out = feed_catalog.search(q, tag=tag, lang=lang, kind=type, limit=limit, offset=offset,
                              base=_base(db), subscribed=_subscribed(db, request))
    out["rsshub_base_url"] = _base(db)
    return out


@router.get("/feeds/tags", summary="订阅源目录的标签和来源统计")
def catalog_tags(limit: int = Query(default=40, ge=1, le=200)) -> dict:
    return {"tags": feed_catalog.tags(limit), **feed_catalog.stats()}


@router.get("/feeds/{entry_id}", summary="订阅源目录里的一条")
def catalog_entry(entry_id: str, request: Request, db: Session = Depends(get_db)) -> dict:
    e = feed_catalog.by_id().get(entry_id)
    if e is None:
        raise HTTPException(404, "目录里没有这一条")
    return feed_catalog.public(e, _base(db), _subscribed(db, request))


class SubscribeIn(BaseModel):
    params: dict[str, str] = Field(default_factory=dict, description="RSSHub 路由参数，例如 {\"user\": \"DIYgod\"}")
    folder: str | None = Field(default=None, max_length=120, description="放进哪个分组；不存在会自动新建")
    title: str | None = Field(default=None, max_length=300, description="自定义名称，默认用目录里的名字")


@router.post("/feeds/{entry_id}/subscribe", status_code=201, summary="订阅目录里的一个源（放进分组）")
def subscribe(entry_id: str, body: SubscribeIn, background_tasks: BackgroundTasks, request: Request, db: Session = Depends(get_db)) -> dict:
    from .routes import FeedIn, add_feed

    e = feed_catalog.by_id().get(entry_id)
    if e is None:
        raise HTTPException(404, "目录里没有这一条")
    try:
        url = feed_catalog.feed_url(e, _base(db), body.params or None)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not url:
        raise HTTPException(422, f"这个 RSSHub 路由需要参数：{', '.join(e.get('required', []))}")
    title = (body.title or "").strip() or e.get("title") or None
    feed = add_feed(FeedIn(kind=FeedKind.rss, external_id=url, title=title, folder=body.folder), background_tasks, request, db)
    return {"feed": feed.model_dump(mode="json"), "feed_url": url}
