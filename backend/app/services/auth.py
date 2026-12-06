"""登录、会话和权限（多用户，2026-10-09）。

谁在调接口，只有三种：

* **宿主机 runner**（ops/*.py、pipeline/*.mjs）：`Authorization: Bearer <INFOHUB_AUTH_TOKEN>`，
  当管理员用。它们不登录、没有 cookie。
* **管理员**：网页登录，什么都能做——就是原来单人用时的全部权限。
* **普通用户（member）**：网页 / App 登录（可以自己注册，2026-12-05）。按能力分三层：
  - USER_ROUTES：任何登录用户——阅读器（自己的订阅、分组、模块、已读收藏）、偏好、会员、Agent 令牌和 MCP；
  - CREATOR_ROUTES：创作者会员（services/billing.py）——传素材、出片、稿件台、管线、发布账号、发布记录，
    没开通返回 402；
  - 其余一律只给管理员（默认拒绝：以后加的新接口不在表里，普通用户天然碰不到）。
  API 令牌也走同一套：令牌勾了的权限 ∩ 令牌主人本来能做的。

「只能动自己的」不在这里查——那要知道请求里的任务或素材包是谁的，由各个接口自己按
owner_id 过滤（api/routes.py 的 createhub 段、api/workbench.py 的上传段）。

密码用标准库 hashlib.scrypt：不为一个哈希函数往镜像里加依赖（服务器拉不动 Docker Hub，
重建依赖层是部署时最容易失败的一步）。
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import CreateTask, User, UserSession

log = logging.getLogger(__name__)

COOKIE = "infohub_session"
ROLES = ("admin", "member")
TZ = ZoneInfo("Asia/Shanghai")

# 接口表：(方法, 路由模板)。模板就是 FastAPI 里声明的那个字符串，带 /api 前缀，
# 不是请求里的实际路径——所以 /createhub/tasks/jobs/next 这种和 /{task_id} 长得像的不会被误放行。
USER_ROUTES: frozenset[tuple[str, str]] = frozenset({
    # 手机 App 自动更新：普通用户的手机也要能更新（仍需登录）。
    ("GET", "/api/app/android/latest"),
    ("GET", "/api/app/android/download"),
    ("GET", "/api/preferences"),
    ("PUT", "/api/preferences"),
    ("PATCH", "/api/preferences"),
    ("GET", "/api/ai/usage"),
    ("GET", "/api/config"),
    ("GET", "/api/home"),
    # 阅读器：每个接口都按「我的订阅」过滤（api/routes.py + services/tenancy.py）。
    ("GET", "/api/feeds"),
    ("POST", "/api/feeds"),
    ("POST", "/api/feeds/discover"),
    ("POST", "/api/feeds/preview"),
    ("POST", "/api/feeds/import/opml"),
    ("GET", "/api/feeds/export.opml"),
    ("POST", "/api/feeds/reorder"),
    ("GET", "/api/feeds/{feed_id}"),
    ("PATCH", "/api/feeds/{feed_id}"),
    ("DELETE", "/api/feeds/{feed_id}"),
    ("GET", "/api/feeds/{feed_id}/entries"),
    ("GET", "/api/feeds/{feed_id}/rss.xml"),
    ("GET", "/api/channels/design-sites"),
    ("GET", "/api/design/assets/{key}.webp"),
    ("GET", "/api/design/image"),
    ("GET", "/api/entries"),
    ("GET", "/api/entries/stats"),
    ("POST", "/api/entries/mark-read"),
    ("POST", "/api/entries/mark-all-read"),
    ("GET", "/api/entries/{entry_id}"),
    ("PATCH", "/api/entries/{entry_id}"),
    ("POST", "/api/entries/{entry_id}/fetch-content"),
    ("POST", "/api/entries/{entry_id}/ai-page"),
    ("POST", "/api/entries/{entry_id}/summarize"),
    ("POST", "/api/entries/{entry_id}/translate"),
    ("GET", "/api/folders"),
    ("POST", "/api/folders"),
    ("POST", "/api/folders/reorder"),
    ("GET", "/api/folders/{folder_id}"),
    ("PATCH", "/api/folders/{folder_id}"),
    ("DELETE", "/api/folders/{folder_id}"),
    ("GET", "/api/folders/{folder_id}/feeds"),
    ("GET", "/api/folders/{folder_id}/entries"),
    # 划线高亮与笔记（2026-12-06）
    ("GET", "/api/notes"),
    ("GET", "/api/entries/{entry_id}/notes"),
    ("POST", "/api/entries/{entry_id}/notes"),
    ("PATCH", "/api/notes/{note_id}"),
    ("DELETE", "/api/notes/{note_id}"),
    # 文件夹 AI 每日日报（2026-12-06）
    ("GET", "/api/folder-digests"),
    ("GET", "/api/folders/{folder_id}/digests"),
    ("GET", "/api/folder-digests/{digest_id}"),
    ("POST", "/api/folders/{folder_id}/digests/generate"),
    ("DELETE", "/api/folder-digests/{digest_id}"),
    # 网页内嵌 AI Agent 助手（2026-12-06）：按用户层级放行对应工具。
    ("GET", "/api/agent/status"),
    ("POST", "/api/agent/chat"),
    ("GET", "/api/channel-modules"),
    ("POST", "/api/channel-modules"),
    ("PATCH", "/api/channel-modules/{module_id}"),
    ("DELETE", "/api/channel-modules/{module_id}"),
    ("GET", "/api/catalog/feeds"),
    ("GET", "/api/catalog/feeds/tags"),
    ("GET", "/api/catalog/feeds/{entry_id}"),
    ("POST", "/api/catalog/feeds/{entry_id}/subscribe"),
    ("GET", "/api/presets"),
    ("POST", "/api/presets/{name}"),
    # 外部 Agent 执行器（2026-12-06，api/ai_jobs.py）：只领得到自己的任务。
    ("GET", "/api/ai/jobs/next"),
    ("POST", "/api/ai/jobs/{job_id}/result"),
    ("POST", "/api/ai/jobs/{job_id}/fail"),
    ("POST", "/api/ai/jobs/{job_id}/lease"),
    ("GET", "/api/ai/jobs"),
    ("DELETE", "/api/ai/runners/{runner_id}"),
    # 插件（2026-12-06，api/plugins.py）：接口里再按插件的启用、能力层级、对外开放过滤；管理动作只给管理员。
    ("GET", "/api/plugins"),
    ("GET", "/api/plugins/{plugin_id}"),
    ("GET", "/api/plugins/{plugin_id}/items"),
    ("POST", "/api/plugins/{plugin_id}/trigger"),
    ("GET", "/api/plugins/{plugin_id}/requests"),
    # 会员
    ("GET", "/api/billing/me"),
    ("POST", "/api/billing/redeem"),
    # Agent 令牌（非管理员只能在 App 里建，api/integrations.py）和 MCP（只认令牌，api/auth.require_access）。
    ("GET", "/api/integrations/api/tokens"),
    ("POST", "/api/integrations/api/tokens"),
    ("DELETE", "/api/integrations/api/tokens/{token_id}"),
    ("GET", "/api/integrations/api/catalog"),
    ("GET", "/api/integrations/api/openapi.json"),
    ("GET", "/api/integrations/api/mcp-tools"),
    ("GET", "/api/mcp"),
    ("POST", "/api/mcp"),
    ("DELETE", "/api/mcp"),
})

# 创作者会员才能用（管理员也能）：都已按 owner_id 隔离，只动得了自己的。
CREATOR_ROUTES: frozenset[tuple[str, str]] = frozenset({
    ("GET", "/api/pipelines"),
    ("POST", "/api/pipelines"),
    ("GET", "/api/pipelines/node-types"),
    ("POST", "/api/pipelines/validate"),
    ("PATCH", "/api/pipelines/{pipe_id}"),
    ("PUT", "/api/pipelines/{pipe_id}/graph"),
    ("DELETE", "/api/pipelines/{pipe_id}"),
    ("POST", "/api/pipelines/{pipe_id}/run"),
    ("GET", "/api/pipelines/{pipe_id}/runs"),
    ("GET", "/api/pipelines/{pipe_id}/items"),
    ("GET", "/api/createhub/tasks"),
    ("POST", "/api/createhub/tasks/{task_id}/retry"),
    ("DELETE", "/api/createhub/tasks/{task_id}"),
    ("GET", "/api/createhub/tasks/{task_id}/video"),
    ("GET", "/api/workbench/uploads"),
    ("POST", "/api/workbench/uploads"),
    ("PATCH", "/api/workbench/uploads/{upload_id}"),
    ("DELETE", "/api/workbench/uploads/{upload_id}"),
    ("PUT", "/api/workbench/uploads/{upload_id}/files/{name}"),
    ("GET", "/api/workbench/uploads/{upload_id}/files/{name}"),
    ("DELETE", "/api/workbench/uploads/{upload_id}/files/{name}"),
    ("POST", "/api/workbench/uploads/{upload_id}/video"),
    # 稿件台（M6）：只动得了自己的（api/desk.py 按 owner_id 过滤）。
    ("GET", "/api/desk"),
    ("GET", "/api/desk/{task_id}"),
    ("PATCH", "/api/desk/{task_id}"),
    ("POST", "/api/desk/{task_id}/approve"),
    ("POST", "/api/desk/{task_id}/reject"),
    ("POST", "/api/desk/{task_id}/unapprove"),
    ("POST", "/api/desk/{task_id}/redo"),
    ("POST", "/api/desk/{task_id}/republish"),
    # 自己的平台账号（M2，2026-10-10）：建号、扫码登录、查登录（api/accounts.py 按 owner_id 过滤）。
    ("GET", "/api/accounts"),
    ("POST", "/api/accounts"),
    ("PATCH", "/api/accounts/{aid}"),
    ("DELETE", "/api/accounts/{aid}"),
    ("POST", "/api/accounts/{aid}/check"),
    ("POST", "/api/accounts/{aid}/login"),
    ("GET", "/api/accounts/{aid}/login"),
    ("POST", "/api/accounts/{aid}/login/input"),
    ("POST", "/api/accounts/{aid}/login/cancel"),
    ("GET", "/api/accounts/{aid}/login.png"),
    # 账号连接（2026-12-05）：只看二维码、导入 Cookie、退出。采集号这些动作接口里再拦一道（只许管理员）。
    ("GET", "/api/accounts/{aid}/login/qr.jpg"),
    ("POST", "/api/accounts/{aid}/cookies"),
    ("POST", "/api/accounts/{aid}/logout"),
    ("POST", "/api/accounts/route"),
    ("GET", "/api/workbench/ops/{ops_id}"),
    ("GET", "/api/publish/log"),
    ("GET", "/api/createhub/tasks/{task_id}"),
})

# 老名字：以前「成员能用的」= 现在普通用户 + 创作者两层。
MEMBER_ROUTES = USER_ROUTES | CREATOR_ROUTES


def route_level(key: tuple[str, str]) -> str:
    """一个接口要哪一层能力：user / creator / admin。"""
    if key in USER_ROUTES:
        return "user"
    if key in CREATOR_ROUTES:
        return "creator"
    return "admin"

# 不看登录、由接口自己验口令的：外部推送内容（X-Push-Token，见 routes.py 的 push_entries）。
OPEN_ROUTES: frozenset[tuple[str, str]] = frozenset({
    ("POST", "/api/feeds/{feed_id}/entries"),
})


@dataclass(frozen=True)
class Principal:
    """这次请求是谁。runner 没有 user_id。"""

    user_id: int | None
    username: str
    role: str
    # 创作者会员有效（管理员恒为真）。解析时查一次 memberships（api/auth._resolve）。
    creator: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def can(self, level: str) -> bool:
        if self.is_admin:
            return True
        if level == "user":
            return self.user_id is not None
        if level == "creator":
            return self.creator
        return False


RUNNER = Principal(user_id=None, username="runner", role="admin", creator=True)


# ------------------------------------------------------------------ 密码
_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, want = stored.split("$")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got.hex(), want)


def check_password_strength(password: str) -> None:
    if len(password) < 8:
        raise ValueError("密码至少 8 位")
    if len(password) > 200:
        raise ValueError("密码太长")


# ------------------------------------------------------------------ 会话
def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    db.add(UserSession(
        token_hash=_token_hash(token), user_id=user.id, expires_at=now + timedelta(days=settings.session_days)
    ))
    user.last_login_at = now
    # 顺手清掉过期的，表不会无限长。
    db.execute(delete(UserSession).where(UserSession.expires_at < now))
    return token


def user_for_session(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    row = db.execute(
        select(UserSession).where(UserSession.token_hash == _token_hash(token))
    ).scalar_one_or_none()
    if row is None or row.expires_at < datetime.now(timezone.utc):
        return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    return user


def end_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))


def end_all_sessions(db: Session, user_id: int) -> None:
    db.execute(delete(UserSession).where(UserSession.user_id == user_id))


def runner_token_ok(authorization: str | None) -> bool:
    if not settings.auth_token or not authorization:
        return False
    return hmac.compare_digest(authorization, f"Bearer {settings.auth_token}")


# ------------------------------------------------------------------ 登录失败限速
# 进程内计数就够：一台 api 容器，重启清零也无妨。按用户名和来源 IP 各记一份。
_FAILS: dict[str, list[float]] = {}
_FAIL_WINDOW = 15 * 60
_FAIL_MAX = 10


def login_blocked(*keys: str) -> bool:
    now = time.monotonic()
    for k in keys:
        hits = [t for t in _FAILS.get(k, []) if now - t < _FAIL_WINDOW]
        _FAILS[k] = hits
        if len(hits) >= _FAIL_MAX:
            return True
    return False


def login_failed(*keys: str) -> None:
    now = time.monotonic()
    for k in keys:
        _FAILS.setdefault(k, []).append(now)


def login_succeeded(*keys: str) -> None:
    for k in keys:
        _FAILS.pop(k, None)


# ------------------------------------------------------------------ 首个管理员
def bootstrap_admin(db: Session) -> None:
    """users 表是空的就建一个管理员。不这样做，第一次部署完谁都登不进去。

    给了 INFOHUB_ADMIN_PASSWORD 就用它；没给就随机生成一个，写进
    <data_dir>/initial-admin-password.txt（宿主机上就是 $INFOHUB_STORE/app/ 下），也打一行日志。
    """
    if db.execute(select(func.count()).select_from(User)).scalar_one():
        return
    username = (settings.admin_user or "admin").strip() or "admin"
    password = settings.admin_password
    generated = not password
    if generated:
        password = secrets.token_urlsafe(12)
    db.add(User(username=username, password_hash=hash_password(password), role="admin", display_name="管理员"))
    db.flush()
    if generated:
        path = settings.data_dir / "initial-admin-password.txt"
        try:
            path.write_text(f"username: {username}\npassword: {password}\n", encoding="utf-8")
            path.chmod(0o600)
            log.warning("已创建管理员 %s，随机密码写在 %s（登录后请改掉，然后删掉这个文件）", username, path)
        except OSError:
            log.warning("已创建管理员 %s，随机密码：%s（登录后请改掉）", username, password)
    else:
        log.info("已按 INFOHUB_ADMIN_USER / INFOHUB_ADMIN_PASSWORD 创建管理员 %s", username)


# ------------------------------------------------------------------ 出片额度
def today_start_utc() -> datetime:
    now = datetime.now(TZ)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def video_quota(user: User) -> int:
    return user.daily_video_quota if user.daily_video_quota is not None else settings.member_daily_video_quota


def videos_today(db: Session, user_id: int) -> int:
    """今天（北京时间）这个人排过、或重试过的出片任务条数。"""
    return db.execute(
        select(func.count()).select_from(CreateTask).where(
            CreateTask.owner_id == user_id, CreateTask.requested_at >= today_start_utc()
        )
    ).scalar_one()
