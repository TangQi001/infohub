"""稿件台接口（M6，2026-10-09）。规则在 services/desk.py。

成员也能用（services/auth.MEMBER_ROUTES 里列着）：看、改、通过、退回、重做、重新发布**自己的**稿件。
通过时选的发布目标只会落到内容主人自己的号上（发布队列按 owner 选号，2026-10-10）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import CreateTask, CreateTaskStatus, User
from ..services import desk
from .auth import principal_of
from .routes import check_video_quota

router = APIRouter(prefix="/desk")

# 稿件台上的几栏：每栏对应的筛选条件。
VIEWS = {
    "making": "出片中",       # 排队、生成中、失败
    "review": "待确认",
    "approved": "已通过",      # 通过了、还没发出去（含排着等发布的）
    "published": "已发布",
    "rejected": "已退回",
    "all": "全部",
}


def _task(db: Session, request: Request, task_id: int) -> CreateTask:
    task = db.get(CreateTask, task_id)
    p = principal_of(request)
    if not task or (not p.is_admin and task.owner_id != p.user_id):
        raise HTTPException(404, "没有这条稿件")
    return task


def _names(db: Session) -> dict[int, str]:
    return {u.id: (u.display_name or u.username) for u in db.execute(select(User)).scalars()}


def _filter(stmt, view: str):
    T = CreateTask
    if view == "making":
        return stmt.where(T.status.in_([CreateTaskStatus.pending, CreateTaskStatus.running, CreateTaskStatus.failed]))
    if view == "review":
        return stmt.where(T.status == CreateTaskStatus.ready, T.review_status == "review")
    if view == "approved":
        return stmt.where(T.review_status == "approved", (T.publish_status.is_(None)) | T.publish_status.in_(["queued", "publishing", "failed", "partial"]))
    if view == "published":
        return stmt.where(T.publish_status == "done")
    if view == "rejected":
        return stmt.where(T.review_status == "rejected")
    return stmt


@router.get("")
def list_desk(
    request: Request,
    view: str = Query(default="review"),
    limit: int = Query(default=60, ge=1, le=300),
    db: Session = Depends(get_db),
) -> dict:
    if view not in VIEWS:
        raise HTTPException(400, f"view 只能是 {' / '.join(VIEWS)}")
    p = principal_of(request)
    base = select(CreateTask)
    if not p.is_admin:
        base = base.where(CreateTask.owner_id == p.user_id)
    counts = {v: db.scalar(select(func.count()).select_from(_filter(base, v).subquery())) for v in VIEWS}
    rows = db.execute(_filter(base, view).order_by(CreateTask.id.desc()).limit(limit)).scalars().all()
    names = _names(db) if p.is_admin else {}
    return {
        "view": view,
        "views": [{"id": v, "label": label, "count": counts[v]} for v, label in VIEWS.items()],
        "items": [desk.out(t, member=not p.is_admin, owner_name=names.get(t.owner_id)) for t in rows],
    }


@router.get("/{task_id}")
def get_item(task_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    t = _task(db, request, task_id)
    p = principal_of(request)
    names = _names(db) if p.is_admin else {}
    return desk.out(t, member=not p.is_admin, owner_name=names.get(t.owner_id), full=True)


class ApproveIn(BaseModel):
    # {平台: 账号key}。不给 = 沿用稿件上已有的发布目标。
    targets: dict[str, str] | None = None
    # 通过的同时排进发布队列（有目标时）。false = 只标「通过」，先不发。
    publish: bool = True


def _apply(fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except desk.DeskError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{task_id}/approve")
def approve(task_id: int, body: ApproveIn, request: Request, db: Session = Depends(get_db)) -> dict:
    t = _task(db, request, task_id)
    p = principal_of(request)
    _apply(desk.approve, db, t, by=p.user_id, targets=body.targets, publish=body.publish)
    db.commit()
    return get_item(task_id, request, db)


@router.post("/{task_id}/reject")
def reject(task_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    t = _task(db, request, task_id)
    _apply(desk.reject, db, t, by=principal_of(request).user_id)
    db.commit()
    return get_item(task_id, request, db)


@router.post("/{task_id}/unapprove")
def unapprove(task_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    t = _task(db, request, task_id)
    _apply(desk.back_to_review, t)
    db.commit()
    return get_item(task_id, request, db)


class PublishNowIn(BaseModel):
    platform: str = Field(min_length=2, max_length=20)


@router.post("/{task_id}/publish-now", status_code=202)
def publish_now(task_id: int, body: PublishNowIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """管理员：这一条现在就发到这个平台（不等队列、不看时间窗）。由 browser 容器去发，返回一条 ops 请求，网页轮询它。"""
    if not principal_of(request).is_admin:
        raise HTTPException(403, "只有管理员能立即发布")
    t = _task(db, request, task_id)
    if t.review_status != "approved":
        raise HTTPException(409, "先通过，再发布")
    if body.platform not in desk.loads(t.publish_targets, {}):
        raise HTTPException(409, "发布目标里没有这个平台：先在「通过」里勾上它")
    from .workbench import _ops_out, _queue_ops

    r = _queue_ops(db, "publish_now", {"task_id": task_id, "platform": body.platform})
    db.commit()
    return _ops_out(r)


@router.post("/{task_id}/republish")
def republish(task_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    t = _task(db, request, task_id)
    _apply(desk.republish, t)
    db.commit()
    return get_item(task_id, request, db)


class RedoIn(BaseModel):
    note: str = Field(default="", max_length=1000)


@router.post("/{task_id}/redo")
def redo(task_id: int, body: RedoIn, request: Request, db: Session = Depends(get_db)) -> dict:
    t = _task(db, request, task_id)
    # 重做是再花一次钱：成员照样占当天额度（今天排过的这条不重复算）。
    from ..services import auth as authsvc

    if t.requested_at < authsvc.today_start_utc():
        check_video_quota(db, request)
    _apply(desk.redo, t, note=body.note)
    db.commit()
    return get_item(task_id, request, db)


class MetaIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    title_short: str | None = Field(default=None, max_length=60)
    desc: str | None = Field(default=None, max_length=2000)
    tags: list[str] | None = None


@router.patch("/{task_id}")
def update(task_id: int, body: MetaIn, request: Request, db: Session = Depends(get_db)) -> dict:
    t = _task(db, request, task_id)
    _apply(desk.update_meta, t, body.model_dump(exclude_none=True))
    db.commit()
    return get_item(task_id, request, db)
