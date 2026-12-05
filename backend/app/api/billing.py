"""会员与兑换码（2026-12-05）。

用户：看自己的套餐、用量；输兑换码开通 / 续费创作者。
管理员：批量生成兑换码（明文只返回这一次）、看码的使用情况、作废没用过的码、给某人加 / 减天数、看流水。
以后接在线支付：webhook 验签后调 services/billing.extend(ref=支付单号) 即可，同一单重发不会重复加。
"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import BillingEvent, RedeemCode, User
from ..services import billing, runtime_settings
from .auth import principal_of, require_admin

router = APIRouter(prefix="/billing", tags=["billing"])

CREATOR_PERKS = [
    "CreateHub：上传素材、视频管线、自动出片",
    "稿件台审核与一键发布到各平台",
    "绑定自己的发布账号，查看发布记录",
    "订阅 X / 小红书 / 国内平台搜索等来源",
    "后台痛点扫描、整源 AI 页面",
    "更多订阅数和每日 AI 次数",
]


def _me(db: Session, user_id: int) -> dict:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(401, "请先登录")
    conf = runtime_settings.load(db)
    return {
        **billing.entitlements(db, user),
        "purchase_note": str(conf.get("billing_purchase_note") or ""),
        "perks": CREATOR_PERKS,
        "free_limits": {
            "max_feeds": int(conf.get("plan_free_max_feeds") or 0),
            "ai_daily": int(conf.get("plan_free_ai_daily") or 0),
        },
        "creator_limits": {
            "max_feeds": int(conf.get("plan_creator_max_feeds") or 0),
            "ai_daily": int(conf.get("plan_creator_ai_daily") or 0),
        },
    }


def _uid(request: Request) -> int:
    p = principal_of(request)
    if p.user_id is None:
        raise HTTPException(400, "runner 没有会员")
    return p.user_id


@router.get("/me", summary="我的套餐、到期时间和今天的用量")
def my_plan(request: Request, db: Session = Depends(get_db)) -> dict:
    return _me(db, _uid(request))


class RedeemIn(BaseModel):
    code: str = Field(min_length=4, max_length=80)


@router.post("/redeem", summary="输入兑换码开通或续费创作者")
def redeem(body: RedeemIn, request: Request, db: Session = Depends(get_db)) -> dict:
    from ..services import auth as authsvc
    uid = _uid(request)
    key = f"redeem:{uid}"
    if authsvc.login_blocked(key):
        raise HTTPException(429, "试错太多次，15 分钟后再试")
    try:
        billing.redeem(db, uid, body.code)
    except HTTPException as exc:
        if exc.status_code == 400:
            authsvc.login_failed(key)
        raise
    db.commit()
    return _me(db, uid)


# ------------------------------------------------------------------ 管理员
class CodesIn(BaseModel):
    count: int = Field(ge=1, le=500)
    days: int = Field(ge=1, le=3660)
    batch: str = Field(default="", max_length=60)
    note: str = Field(default="", max_length=200)


@router.post("/codes", status_code=201, dependencies=[Depends(require_admin)], summary="批量生成兑换码")
def create_codes(body: CodesIn, response: Response, db: Session = Depends(get_db)) -> dict:
    batch = body.batch.strip() or f"batch-{secrets.token_hex(3)}"
    codes = billing.generate_codes(db, count=body.count, days=body.days, batch=batch, note=body.note.strip())
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"batch": batch, "days": body.days, "codes": codes}


def _code_out(row: RedeemCode, names: dict[int, str]) -> dict:
    return {
        "id": row.id, "hint": row.hint, "plan": row.plan, "days": row.days, "batch": row.batch, "note": row.note,
        "used_by": row.used_by, "used_by_name": names.get(row.used_by) if row.used_by else None,
        "used_at": row.used_at, "created_at": row.created_at,
    }


@router.get("/codes", dependencies=[Depends(require_admin)], summary="兑换码列表（只显示末四位）")
def list_codes(
    db: Session = Depends(get_db),
    batch: str | None = Query(default=None, max_length=60),
    used: bool | None = None,
    limit: int = Query(default=200, ge=1, le=2000),
) -> dict:
    stmt = select(RedeemCode)
    if batch:
        stmt = stmt.where(RedeemCode.batch == batch)
    if used is True:
        stmt = stmt.where(RedeemCode.used_by.is_not(None))
    elif used is False:
        stmt = stmt.where(RedeemCode.used_by.is_(None))
    rows = db.execute(stmt.order_by(RedeemCode.id.desc()).limit(limit)).scalars().all()
    ids = {r.used_by for r in rows if r.used_by}
    names = dict(db.execute(select(User.id, User.username).where(User.id.in_(ids))).all()) if ids else {}
    batches = db.execute(
        select(RedeemCode.batch, func.count(RedeemCode.id), func.count(RedeemCode.used_by))
        .group_by(RedeemCode.batch).order_by(func.max(RedeemCode.id).desc())
    ).all()
    return {
        "codes": [_code_out(r, names) for r in rows],
        "batches": [{"batch": b, "total": t, "used": u} for b, t, u in batches],
    }


@router.delete("/codes/{code_id}", status_code=204, dependencies=[Depends(require_admin)], summary="作废一个没用过的兑换码")
def void_code(code_id: int, db: Session = Depends(get_db)) -> Response:
    row = db.get(RedeemCode, code_id)
    if row is None:
        raise HTTPException(404, "没有这个兑换码")
    if row.used_by is not None:
        raise HTTPException(409, "已经用掉的码不能作废；要收回会员请用「调整天数」")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


class GrantIn(BaseModel):
    user_id: int = Field(ge=1)
    days: int = Field(ge=-3660, le=3660)
    note: str = Field(default="", max_length=300)


@router.post("/grant", summary="给某个用户加或减会员天数")
def grant(body: GrantIn, request: Request, db: Session = Depends(get_db), admin=Depends(require_admin)) -> dict:
    if body.days == 0:
        raise HTTPException(422, "天数不能是 0")
    user = db.get(User, body.user_id)
    if user is None:
        raise HTTPException(404, "没有这个用户")
    billing.extend(
        db, user.id, days=body.days, kind="grant" if body.days > 0 else "revoke",
        ref=f"admin:{admin.user_id}:{secrets.token_hex(8)}", note=body.note.strip() or f"管理员 {admin.username}",
    )
    db.commit()
    exp = billing.active_until(db, user.id)
    return {"user_id": user.id, "plan": billing.plan_of(db, user), "plan_expires_at": exp.isoformat() if exp else None}


@router.get("/events", dependencies=[Depends(require_admin)], summary="会员变动流水")
def events(
    db: Session = Depends(get_db),
    user_id: int | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    stmt = select(BillingEvent, User.username).join(User, User.id == BillingEvent.user_id, isouter=True)
    if user_id is not None:
        stmt = stmt.where(BillingEvent.user_id == user_id)
    rows = db.execute(stmt.order_by(BillingEvent.id.desc()).limit(limit)).all()
    return {"events": [
        {"id": e.id, "user_id": e.user_id, "username": name, "kind": e.kind, "plan": e.plan, "days": e.days,
         "note": e.note, "expires_after": e.expires_after, "created_at": e.created_at}
        for e, name in rows
    ]}
