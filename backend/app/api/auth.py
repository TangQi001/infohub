"""登录、退出、改密码、管理员管用户（多用户，2026-10-09）。权限规则在 services/auth.py。"""
from __future__ import annotations

import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import CreateTask, User
from ..services import api_tokens, auth, billing, runtime_settings, tenancy

router = APIRouter(prefix="/auth")

USERNAME_RE = re.compile(r"[A-Za-z0-9_.-]{2,40}")


def _resolve(request: Request, db: Session) -> auth.Principal | None:
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        return cached
    authorization = request.headers.get("authorization")
    token = api_tokens.from_header(authorization)
    if token:
        found = api_tokens.resolve(db, token)
        if found is None:
            return None
        user, scopes = found
        request.state.integration_scopes = scopes
        principal = _principal(db, user)
    elif auth.runner_token_ok(authorization):
        principal = auth.RUNNER
    else:
        user = auth.user_for_session(db, request.cookies.get(auth.COOKIE))
        if user is None:
            return None
        principal = _principal(db, user)
    request.state.principal = principal
    return principal


def _principal(db: Session, user: User) -> auth.Principal:
    return auth.Principal(user_id=user.id, username=user.username, role=user.role,
                          creator=billing.is_creator(db, user))


def current_principal(request: Request, db: Session = Depends(get_db)) -> auth.Principal:
    """这次请求是谁；谁都不是就 401。结果也放进 request.state.principal，给接口里按归属过滤用。"""
    principal = _resolve(request, db)
    if principal is None:
        raise HTTPException(401, "请先登录")
    if getattr(request.state, "integration_scopes", None) is not None:
        # Uses of current_principal inside protected business routes have already
        # passed the scope gate. Standalone account/session routes have not.
        if not getattr(request.state, "integration_access_checked", False):
            raise HTTPException(403, "API 令牌不能管理登录或账号")
    return principal


def require_access(request: Request, db: Session = Depends(get_db)) -> None:
    """挂在所有业务路由上：管理员和 runner 全放行；普通用户按 USER_ROUTES / CREATOR_ROUTES 分层，
    创作者接口没开通会员 402，管理员接口 403。API 令牌要「令牌权限允许」且「令牌主人本来能做」才放行。"""
    route = request.scope.get("route")
    # HEAD 走的是 GET 的路由（视频播放器会先 HEAD 一下）。
    method = "GET" if request.method == "HEAD" else request.method
    key = (method, getattr(route, "path", ""))
    if key in auth.OPEN_ROUTES and not api_tokens.from_header(request.headers.get("authorization")):
        return
    principal = _resolve(request, db)
    if principal is None:
        raise HTTPException(401, "请先登录")
    scopes = getattr(request.state, "integration_scopes", None)
    if scopes is not None:
        if not api_tokens.allows(scopes, *key, proxy_path=request.path_params.get("path")):
            raise HTTPException(403, "API 令牌未获此接口权限")
        _check_level(principal, key)
        request.state.integration_access_checked = True
        return
    if key[1] == api_tokens.MCP_PATH and not principal.is_admin:
        # MCP 只对 App 里发的 Agent 令牌开放；网页登录态不放出 MCP。
        raise HTTPException(403, "MCP 只接受 Agent 令牌：请在 InfoHub App 里生成令牌")
    _check_level(principal, key)


def _check_level(principal: auth.Principal, key: tuple[str, str]) -> None:
    level = auth.route_level(key)
    if principal.can(level):
        return
    if level == "creator" and principal.user_id is not None:
        raise HTTPException(402, billing.CREATOR_REQUIRED)
    raise HTTPException(403, "没有权限")


def require_admin(principal: auth.Principal = Depends(current_principal)) -> auth.Principal:
    if not principal.is_admin:
        raise HTTPException(403, "只有管理员能做这件事")
    return principal


def principal_of(request: Request) -> auth.Principal:
    """接口里取当前用户（require_access 已经跑过）。"""
    p = getattr(request.state, "principal", None)
    if p is None:  # 不该发生：路由都挂了 require_access
        raise HTTPException(401, "请先登录")
    return p


# ------------------------------------------------------------------ 登录
class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)


def _client_ip(request: Request) -> str:
    # Caddy 在前面（web/Caddyfile）：它不信任客户端带来的 X-Forwarded-For，会改写成真实来源。
    # X-Real-IP 它原样透传、客户端能伪造，所以不看。
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0]
    return fwd.strip() or (request.client.host if request.client else "?")


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        auth.COOKIE, token, max_age=settings.session_days * 86400, httponly=True,
        samesite="lax", secure=settings.cookie_secure, path="/",
    )


def _me_out(db: Session, user: User) -> dict:
    ent = billing.entitlements(db, user)
    out = {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "role": user.role,
        "email": user.email,
        "is_admin": user.role == "admin",
        "creator": ent["creator"],
        "plan": ent["plan"],
        "plan_expires_at": ent["expires_at"],
        "limits": ent["limits"],
    }
    if user.role != "admin":
        out["video_quota"] = auth.video_quota(user)
        out["videos_today"] = auth.videos_today(db, user.id)
    return out


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    name = body.username.strip()
    keys = (f"u:{name.lower()}", f"ip:{_client_ip(request)}")
    if auth.login_blocked(*keys):
        raise HTTPException(429, "失败次数太多，15 分钟后再试")
    user = db.execute(select(User).where(func.lower(User.username) == name.lower())).scalar_one_or_none()
    if user is None or not user.is_active or not auth.verify_password(body.password, user.password_hash):
        auth.login_failed(*keys)
        raise HTTPException(401, "用户名或密码不对")
    auth.login_succeeded(*keys)
    token = auth.create_session(db, user)
    db.commit()
    _set_cookie(response, token)
    return _me_out(db, user)


class RegisterIn(BaseModel):
    username: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=200)
    # 邀请制时填：管理员设的邀请码，或者一个有效的兑换码（兑换码同时开通会员）。
    code: str | None = Field(default=None, max_length=80)


EMAIL_RE = re.compile(r"[^@\s]{1,100}@[^@\s]{1,100}\.[^@\s]{1,40}")


@router.get("/signup-info")
def signup_info(db: Session = Depends(get_db)) -> dict:
    """登录页要知道：能不能注册、要不要邀请码。不用登录。"""
    conf = runtime_settings.load(db)
    return {"mode": str(conf.get("signup_mode") or "open")}


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    conf = runtime_settings.load(db)
    mode = str(conf.get("signup_mode") or "open")
    if mode == "closed":
        raise HTTPException(403, "现在不开放注册")
    ip_key = f"reg:{_client_ip(request)}"
    if auth.login_blocked(ip_key):
        raise HTTPException(429, "注册太频繁，过一会儿再试")
    # 每次尝试都记一笔：同一 IP 15 分钟最多 10 次（成功也算，防批量注册）。
    auth.login_failed(ip_key)
    name = body.username.strip()
    if not USERNAME_RE.fullmatch(name):
        raise HTTPException(400, "用户名只能用字母、数字和 _ . -，2 到 40 位")
    email = (body.email or "").strip() or None
    if email and not EMAIL_RE.fullmatch(email):
        raise HTTPException(400, "邮箱格式不对")
    try:
        auth.check_password_strength(body.password)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    code = (body.code or "").strip()
    redeem = None
    if mode == "invite":
        invite = str(conf.get("signup_invite_code") or "").strip()
        if invite and code and secrets.compare_digest(code, invite):
            pass
        else:
            redeem = billing.find_code(db, code) if code else None
            if redeem is None or redeem.used_by is not None:
                raise HTTPException(403, "现在是邀请制：请填写邀请码或有效的兑换码")
    elif code:
        # 开放注册时顺手填的兑换码也认，填错了不挡注册。
        found = billing.find_code(db, code)
        redeem = found if found is not None and found.used_by is None else None
    if db.scalar(select(User.id).where(func.lower(User.username) == name.lower())) is not None:
        raise HTTPException(409, "这个用户名已经有了")
    if email and db.scalar(select(User.id).where(func.lower(User.email) == email.lower())) is not None:
        raise HTTPException(409, "这个邮箱已经注册过了")
    user = User(username=name, email=email, password_hash=auth.hash_password(body.password), role="member",
                display_name=name)
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "这个用户名或邮箱已经有了") from exc
    if redeem is not None:
        billing.redeem(db, user.id, code)
    token = auth.create_session(db, user)
    db.commit()
    _set_cookie(response, token)
    return _me_out(db, user)


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    auth.end_session(db, request.cookies.get(auth.COOKIE))
    db.commit()
    response = Response(status_code=204)
    response.delete_cookie(auth.COOKIE, path="/")
    return response


@router.get("/me")
def me(principal: auth.Principal = Depends(current_principal), db: Session = Depends(get_db)) -> dict:
    if principal.user_id is None:
        return {"id": None, "username": principal.username, "display_name": "runner", "role": principal.role}
    user = db.get(User, principal.user_id)
    if user is None:
        raise HTTPException(401, "请先登录")
    return _me_out(db, user)


class PasswordIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


@router.post("/password")
def change_password(
    body: PasswordIn,
    request: Request,
    response: Response,
    principal: auth.Principal = Depends(current_principal),
    db: Session = Depends(get_db),
) -> dict:
    user = db.get(User, principal.user_id) if principal.user_id else None
    if user is None:
        raise HTTPException(400, "runner 没有密码")
    if not auth.verify_password(body.old_password, user.password_hash):
        raise HTTPException(400, "原密码不对")
    try:
        auth.check_password_strength(body.new_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    user.password_hash = auth.hash_password(body.new_password)
    # 改了密码，别处登着的全部踢掉，只留这一次。
    auth.end_all_sessions(db, user.id)
    token = auth.create_session(db, user)
    db.commit()
    _set_cookie(response, token)
    return {"ok": True}


# ------------------------------------------------------------------ 管理员：用户
class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=1, max_length=200)
    role: str = "member"
    display_name: str = Field(default="", max_length=80)
    daily_video_quota: int | None = Field(default=None, ge=0, le=1000)


class UserPatch(BaseModel):
    role: str | None = None
    display_name: str | None = Field(default=None, max_length=80)
    is_active: bool | None = None
    # 显式给 null 表示「回到全局默认」，所以要和「没给」分开：用 model_fields_set 判断。
    daily_video_quota: int | None = Field(default=None, ge=0, le=1000)
    password: str | None = Field(default=None, max_length=200)


def _user_out(db: Session, user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": user.is_active,
        "daily_video_quota": user.daily_video_quota,
        "effective_quota": None if user.role == "admin" else auth.video_quota(user),
        "videos_today": auth.videos_today(db, user.id),
        "videos_total": db.execute(
            select(func.count()).select_from(CreateTask).where(CreateTask.owner_id == user.id)
        ).scalar_one(),
        "created_at": user.created_at,
        "last_login_at": user.last_login_at,
        "email": user.email,
        "plan": billing.plan_of(db, user),
        "plan_expires_at": (lambda e: e.isoformat() if e else None)(billing.active_until(db, user.id)),
        "feeds": tenancy.count_subs(db, user.id),
    }


def _check_role(role: str) -> str:
    if role not in auth.ROLES:
        raise HTTPException(400, f"角色只能是 {' / '.join(auth.ROLES)}")
    return role


def _active_admins(db: Session) -> int:
    return db.execute(
        select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))
    ).scalar_one()


@router.get("/users", dependencies=[Depends(require_admin)])
def list_users(db: Session = Depends(get_db)) -> dict:
    users = db.execute(select(User).order_by(User.id)).scalars().all()
    return {
        "default_quota": settings.member_daily_video_quota,
        "users": [_user_out(db, u) for u in users],
    }


@router.post("/users", status_code=201, dependencies=[Depends(require_admin)])
def create_user(body: UserIn, db: Session = Depends(get_db)) -> dict:
    name = body.username.strip()
    if not USERNAME_RE.fullmatch(name):
        raise HTTPException(400, "用户名只能用字母、数字和 _ . -，2 到 40 位")
    if db.execute(select(User).where(func.lower(User.username) == name.lower())).scalar_one_or_none():
        raise HTTPException(409, "这个用户名已经有了")
    try:
        auth.check_password_strength(body.password)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    user = User(
        username=name,
        password_hash=auth.hash_password(body.password),
        role=_check_role(body.role),
        display_name=body.display_name.strip(),
        daily_video_quota=body.daily_video_quota,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return _user_out(db, user)


@router.patch("/users/{user_id}")
def update_user(
    user_id: int,
    body: UserPatch,
    principal: auth.Principal = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "没有这个用户")
    demoting = body.role is not None and body.role != "admin" and user.role == "admin"
    disabling = body.is_active is False and user.is_active and user.role == "admin"
    if (demoting or disabling) and _active_admins(db) <= 1:
        raise HTTPException(409, "至少要留一个能用的管理员")
    if body.role is not None:
        user.role = _check_role(body.role)
    if body.display_name is not None:
        user.display_name = body.display_name.strip()
    if body.is_active is not None:
        user.is_active = body.is_active
        if not body.is_active:
            auth.end_all_sessions(db, user.id)
    if "daily_video_quota" in body.model_fields_set:
        user.daily_video_quota = body.daily_video_quota
    if body.password:
        try:
            auth.check_password_strength(body.password)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        user.password_hash = auth.hash_password(body.password)
        auth.end_all_sessions(db, user.id)
    db.commit()
    db.refresh(user)
    return _user_out(db, user)


@router.delete("/users/{user_id}", status_code=204)
def delete_user(
    user_id: int,
    principal: auth.Principal = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Response:
    """删人：任务和素材包还在（owner_id 指向一个不存在的人，只有管理员看得到）；订阅和分组删掉。"""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "没有这个用户")
    if user.id == principal.user_id:
        raise HTTPException(409, "不能删除自己")
    if user.role == "admin" and user.is_active and _active_admins(db) <= 1:
        raise HTTPException(409, "至少要留一个能用的管理员")
    # 阅读侧的东西随人删：订阅逐个退（没人订的源跟着删）、分组、模块；已读收藏和会员由外键级联。
    tenancy.delete_user_data(db, user.id)
    db.delete(user)
    db.commit()
    return Response(status_code=204)
