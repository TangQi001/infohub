"""「信息渠道」里的自建模块（2026-12-03）。

模块 = 一组网站（网页 / RSS / 审美站点）的集合，有名字和图标。设置中心「信息渠道」右边的「＋」
新建模块，再往里加网站；侧栏「模块」点进去只看这个模块的内容。

「审美网站」是第一个模块：第一次列模块时自动建出来，把已有的 design 类源归进去。
只建一次（AppSetting 里记 channel_modules_seeded），用户删了它不会再冒出来。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AppSetting, ChannelModule, Feed, FeedKind

router = APIRouter(prefix="/channel-modules", tags=["channel-modules"])

SEED_FLAG = "channel_modules_seeded"
DESIGN_MODULE = ("审美网站", "🎨")


class ModuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    icon: str | None = Field(default=None, max_length=16)


class ModulePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    icon: str | None = Field(default=None, max_length=16)
    sort_order: int | None = None


class ModuleOut(BaseModel):
    id: int
    name: str
    icon: str
    sort_order: int
    feed_count: int


def seed(db: Session) -> None:
    """第一次用模块时建「审美网站」，把现有审美源放进去。幂等，只跑一次。"""
    if db.get(AppSetting, SEED_FLAG) is not None:
        return
    name, icon = DESIGN_MODULE
    module = db.scalar(select(ChannelModule).where(ChannelModule.name == name))
    if module is None:
        module = ChannelModule(name=name, icon=icon, sort_order=0)
        db.add(module)
        db.flush()
    db.execute(
        update(Feed)
        .where(Feed.kind == FeedKind.design, Feed.module_id.is_(None))
        .values(module_id=module.id)
    )
    db.add(AppSetting(key=SEED_FLAG, value="1"))
    try:
        db.commit()
    except IntegrityError:  # 两个请求同时首次进来：另一个已经建好了
        db.rollback()


def _out(db: Session, modules: list[ChannelModule]) -> list[ModuleOut]:
    counts = dict(
        db.execute(
            select(Feed.module_id, func.count(Feed.id)).where(Feed.module_id.is_not(None)).group_by(Feed.module_id)
        ).all()
    )
    return [
        ModuleOut(id=m.id, name=m.name, icon=m.icon or "🧩", sort_order=m.sort_order, feed_count=counts.get(m.id, 0))
        for m in modules
    ]


def _get(db: Session, module_id: int) -> ChannelModule:
    module = db.get(ChannelModule, module_id)
    if module is None:
        raise HTTPException(404, "没有这个模块")
    return module


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "已经有同名模块") from exc


@router.get("", response_model=list[ModuleOut])
def list_modules(db: Session = Depends(get_db)) -> list[ModuleOut]:
    seed(db)
    modules = list(db.scalars(select(ChannelModule).order_by(ChannelModule.sort_order, ChannelModule.id)))
    return _out(db, modules)


@router.post("", response_model=ModuleOut, status_code=201)
def create_module(body: ModuleIn, db: Session = Depends(get_db)) -> ModuleOut:
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "模块名不能为空")
    seed(db)
    last = db.scalar(select(func.max(ChannelModule.sort_order))) or 0
    module = ChannelModule(name=name, icon=(body.icon or "").strip() or "🧩", sort_order=last + 1)
    db.add(module)
    _commit(db)
    db.refresh(module)
    return _out(db, [module])[0]


@router.patch("/{module_id}", response_model=ModuleOut)
def update_module(module_id: int, body: ModulePatch, db: Session = Depends(get_db)) -> ModuleOut:
    module = _get(db, module_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "模块名不能为空")
        module.name = name
    if body.icon is not None:
        module.icon = body.icon.strip() or "🧩"
    if body.sort_order is not None:
        module.sort_order = body.sort_order
    _commit(db)
    db.refresh(module)
    return _out(db, [module])[0]


@router.delete("/{module_id}", status_code=204)
def delete_module(module_id: int, db: Session = Depends(get_db)) -> Response:
    """删模块不删源：源只是不再属于任何模块，仍在「全部」和原分组里。"""
    module = _get(db, module_id)
    db.execute(update(Feed).where(Feed.module_id == module.id).values(module_id=None))
    db.delete(module)
    db.commit()
    return Response(status_code=204)
