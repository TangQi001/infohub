"""自媒体账号的接口（2026-10-05）。

- 增删改查：名字、定位、内容类型、属性、参与自动发布、默认号。
- 登录：扫码登录和检查登录都要开浏览器，这里只记一条 ops_request，browser 容器（浏览器会话模块，
  app/modules/browser）去跑；扫码时它把浏览器画面和进度写到 createhub/_status/logins/<平台>_<key>.{jpg,json}，
  网页每几秒来取一次。登录态加密存进这个号的 session_enc（2026-10-10 起，不再放 social-auto-upload 的 cookie 目录）。
- 每个号属于一个用户（owner_id）：成员只看得到、动得了自己的号，发布时也只用自己的号。
- 挑号：/accounts/route——稿件台「AI 推荐」用它；发布队列按内容的主人先筛过再挑。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import SocialAccount
from ..services import accounts as svc
from ..services import runtime_settings
from .auth import principal_of
from .workbench import _ops_out, _queue_ops

router = APIRouter(prefix="/accounts")

LOGINS = Path(settings.data_dir) / "createhub" / "_status" / "logins"


def _account(db: Session, aid: int, request: Request | None = None) -> SocialAccount:
    a = db.get(SocialAccount, aid)
    if a is not None and request is not None:
        p = principal_of(request)
        if not p.is_admin and a.owner_id != p.user_id:
            a = None  # 别人的号对成员来说就是不存在
    if a is None:
        raise HTTPException(404, "没有这个账号")
    return a


def _mine(request: Request):
    """这个人能看到的号：管理员全部，成员只有自己的。"""
    p = principal_of(request)
    stmt = select(SocialAccount).order_by(SocialAccount.platform, SocialAccount.id)
    return stmt if p.is_admin else stmt.where(SocialAccount.owner_id == p.user_id)


@router.get("")
def list_accounts(request: Request, for_task: int | None = None, scope: str = Query(default="publish", pattern="^(publish|collect)$"),
                  db: Session = Depends(get_db)) -> dict:
    """for_task：只列这条稿件能发的号（内容的主人的号，规则同发布队列）——管理员给成员的稿件点「通过」时用。

    scope（2026-12-03）：publish = 发布用的号（发布中心的账号页、稿件台挑号）；collect = 采集用的号
    （X 采集号、各平台的搜索号 radar），在「信息渠道 → 社交媒体」里管。两边互不出现。
    """
    svc.ensure_seeded(db)
    db.commit()
    rows = db.execute(_mine(request)).scalars()
    if for_task is not None and principal_of(request).is_admin:
        from ..models import CreateTask

        t = db.get(CreateTask, for_task)
        rows = svc.owner_accounts(db, t.owner_id) if t is not None else []
    rows = [a for a in rows if svc.is_collect_account(a) == (scope == "collect")]
    conf = runtime_settings.load(db)
    mine = {a.id for a in svc.owner_accounts(db, principal_of(request).user_id)}
    plats = svc.COLLECT_PLATFORMS if scope == "collect" else svc.PUBLISH_PLATFORMS
    return {
        "platforms": [{"id": k, "label": v, "media": svc.platform_media(k)} for k, v in plats.items()],
        "kinds": [{"id": k, "label": v} for k, v in svc.KINDS.items()],
        "route_mode": str(conf.get("createhub_account_route") or "default"),
        "accounts": [{**svc.account_out(a), "is_mine": a.id in mine} for a in rows],
    }


class AccountIn(BaseModel):
    platform: str | None = Field(default=None, max_length=20)
    key: str | None = Field(default=None, max_length=32)
    name: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=4000)
    kinds: list[str] | None = None
    tags: list[list[str]] | None = None
    auto: bool | None = None
    is_default: bool | None = None


def _apply(db: Session, a: SocialAccount, body: AccountIn) -> None:
    if body.name is not None:
        a.name = body.name.strip()[:80] or a.name
    if body.note is not None:
        a.note = body.note.strip()
    if body.kinds is not None:
        a.kinds = json.dumps([k for k in body.kinds if k in svc.KINDS], ensure_ascii=False)
    if body.tags is not None:
        clean = [[str(p[0]).strip()[:40], str(p[1]).strip()[:80] if len(p) > 1 else ""] for p in body.tags if p and str(p[0]).strip()]
        a.tags = json.dumps(clean[:30], ensure_ascii=False)
    if body.auto is not None:
        a.auto = body.auto
    if body.is_default:
        # 一个人在一个平台只有一个默认号。
        for other in db.execute(select(SocialAccount).where(SocialAccount.platform == a.platform)).scalars():
            if other.owner_id == a.owner_id:
                other.is_default = other.id == a.id
    elif body.is_default is False:
        a.is_default = False


@router.post("", status_code=201)
def create_account(body: AccountIn, request: Request, db: Session = Depends(get_db)) -> dict:
    if body.platform not in svc.ALL_PLATFORMS:
        raise HTTPException(400, f"平台只能是：{'、'.join(svc.ALL_PLATFORMS)}")
    key = (body.key or "").strip().lower()
    if not key:
        # 没给 key 就编一个：a1、a2……同一个平台里不重复。
        used = {a.key for a in db.execute(select(SocialAccount).where(SocialAccount.platform == body.platform)).scalars()}
        key = next(f"a{i}" for i in range(1, 1000) if f"a{i}" not in used)
    if not svc.KEY_RE.fullmatch(key):
        raise HTTPException(400, "账号标识只能用小写字母、数字、- 和 _（它会成为登录文件名的一部分）")
    if db.execute(select(SocialAccount).where(SocialAccount.platform == body.platform, SocialAccount.key == key)).first():
        raise HTTPException(409, "这个平台已经有同标识的账号了（标识全站唯一，换一个）")
    p = principal_of(request)
    a = SocialAccount(platform=body.platform, key=key, name=(body.name or "").strip() or key,
                      owner_id=None if p.is_admin else p.user_id)
    db.add(a)
    db.flush()
    _apply(db, a, body)
    db.commit()
    return svc.account_out(a)


@router.patch("/{aid}")
def update_account(aid: int, body: AccountIn, request: Request, db: Session = Depends(get_db)) -> dict:
    a = _account(db, aid, request)
    _apply(db, a, body)
    db.commit()
    return svc.account_out(a)


@router.delete("/{aid}", status_code=204)
def delete_account(aid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    """删号，连同加密存着的登录态一起删（要再用得重新扫码）。"""
    db.delete(_account(db, aid, request))
    db.commit()
    return Response(status_code=204)


def _ref(a: SocialAccount) -> dict:
    return {"id": a.id, "platform": a.platform, "key": a.key}


@router.post("/{aid}/check", status_code=202)
def check_account(aid: int, request: Request, db: Session = Depends(get_db)) -> dict:
    r = _queue_ops(db, "account_check", _ref(_account(db, aid, request)))
    db.commit()
    return _ops_out(r)


@router.post("/{aid}/login", status_code=202)
def start_login(aid: int, request: Request, db: Session = Depends(get_db)) -> dict:
    """开始扫码登录。助手在后台起浏览器，马上回话；进度看 GET /{aid}/login。"""
    r = _queue_ops(db, "account_login", _ref(_account(db, aid, request)))
    db.commit()
    return _ops_out(r)


class InputIn(BaseModel):
    """网页上对登录画面的一次操作。x、y 是画面上的比例（0–1）。"""

    type: str = Field(pattern="^(click|type|key|scroll|reload)$")
    x: float | None = Field(default=None, ge=0, le=1)
    y: float | None = Field(default=None, ge=0, le=1)
    text: str | None = Field(default=None, max_length=64)
    key: str | None = Field(default=None, pattern="^(Enter|Backspace|Tab|Escape|ArrowUp|ArrowDown|ArrowLeft|ArrowRight|Delete)$")
    dx: int | None = Field(default=None, ge=-3000, le=3000)
    dy: int | None = Field(default=None, ge=-3000, le=3000)


@router.post("/{aid}/login/input", status_code=202)
def login_input(aid: int, body: InputIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """点一下、输验证码、按回车……照着做到服务器上那个登录页上。"""
    a = _account(db, aid, request)
    cmd = {k: v for k, v in body.model_dump().items() if v is not None}
    # 带个时间戳：连点两下同一个位置是常事，不能被「同样的请求已经在排队」去重吞掉。
    payload = {**_ref(a), "input": cmd, "t": datetime.now(timezone.utc).timestamp()}
    r = _queue_ops(db, "account_login_input", payload)
    db.commit()
    return _ops_out(r)


@router.post("/{aid}/login/cancel", status_code=202)
def cancel_login(aid: int, request: Request, db: Session = Depends(get_db)) -> dict:
    r = _queue_ops(db, "account_login_cancel", _ref(_account(db, aid, request)))
    db.commit()
    return _ops_out(r)


def _login_file(a: SocialAccount, ext: str) -> Path:
    return LOGINS / f"{a.platform}_{a.key}.{ext}"


@router.get("/{aid}/login")
def login_state(aid: int, request: Request, db: Session = Depends(get_db)) -> dict:
    a = _account(db, aid, request)
    try:
        state = json.loads(_login_file(a, "json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {"state": "idle"}
    img = _login_image(a)
    state["image"] = img is not None
    state["image_mtime"] = img.stat().st_mtime if img else None
    try:
        state["page"] = json.loads(_login_file(a, "page.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state["page"] = None
    state["account"] = svc.account_out(a)
    return state


def _login_image(a: SocialAccount) -> Path | None:
    """登录画面：远程浏览器的实时画面（jpg）优先，老的二维码图（png）兜底。"""
    for ext in ("jpg", "png"):
        p = _login_file(a, ext)
        if p.is_file():
            return p
    return None


@router.get("/{aid}/login.png")
def login_image(aid: int, request: Request, db: Session = Depends(get_db)) -> FileResponse:
    img = _login_image(_account(db, aid, request))
    if img is None:
        raise HTTPException(404, "还没有画面")
    media = "image/jpeg" if img.suffix == ".jpg" else "image/png"
    return FileResponse(img, media_type=media, headers={"Cache-Control": "no-store"})


class StatusIn(BaseModel):
    ok: bool | None = None
    detail: str = Field(default="", max_length=2000)


@router.post("/{aid}/login-status")
def set_login_status(aid: int, body: StatusIn, db: Session = Depends(get_db)) -> dict:
    """宿主机助手检查完登录回写到这里。"""
    a = _account(db, aid)
    a.logged_in = body.ok
    a.detail = body.detail
    a.checked_at = datetime.now(timezone.utc)
    db.commit()
    return svc.account_out(a)


class RouteIn(BaseModel):
    title: str = Field(default="", max_length=600)
    summary: str = Field(default="", max_length=6000)
    kind: str = Field(default="", max_length=20)
    platforms: list[str] = Field(min_length=1, max_length=10)
    mode: str | None = Field(default=None, pattern="^(default|ai)$")
    # 给哪条稿件挑：管理员给成员的稿件挑号时，在成员自己的号里挑。
    task_id: int | None = None


@router.post("/route")
def route_accounts(body: RouteIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """这条视频在每个平台发哪个号。稿件台「AI 推荐」传 mode=ai；自动发布不传，按设置走。
    只在调用的人自己能用的号里挑（和发布队列同一条规则：services/accounts.owner_accounts）。"""
    svc.ensure_seeded(db)
    db.commit()
    plats = [p for p in body.platforms if p in svc.PUBLISH_PLATFORMS]  # 采集号（X）从不拿来发布
    conf = runtime_settings.load(db)
    p = principal_of(request)
    owner = p.user_id
    if body.task_id is not None and p.is_admin:
        from ..models import CreateTask

        t = db.get(CreateTask, body.task_id)
        owner = t.owner_id if t is not None else owner
    from ..services import user_preferences
    conf = user_preferences.effective(db, conf, owner)
    mine = svc.owner_accounts(db, owner)
    return {
        "mode": body.mode or str(conf.get("createhub_account_route") or "default"),
        "accounts": svc.route(db, conf, title=body.title, summary=body.summary, kind=body.kind, platforms=plats,
                              mode=body.mode, accounts=mine, owner_id=owner),
    }
