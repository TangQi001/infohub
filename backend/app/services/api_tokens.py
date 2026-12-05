"""Scoped integration credentials and their public route catalog."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import IntegrationToken, User

PREFIX = "ih_api_"
SCOPES = {
    "read": ("读取内容", "分组、订阅、文章、需求雷达、选题和日报"),
    "record": ("写入记录", "创建分组和订阅，向外部推送订阅写入文章"),
    "channels": ("管理渠道", "查询分组和渠道、发现 RSS、添加与配置渠道"),
    "generate": ("生成视频与内容", "提交视频、查看任务并触发日报或雷达生成"),
    "publish_read": ("读取发布数据", "发布记录、作品指标、账号和任务进度"),
    "publish": ("提交发布", "提交视频发布以及知乎、CSDN 图文"),
    "automation_read": ("读取自动化", "查看本机任务和开关状态"),
    "automation_control": ("开关自动化", "启停本机自动化与 InfoHub 定时任务"),
    # 2026-12-03：InfoHub 的每个接口都能给外部 Agent 用。完全访问 = 管理员网页上能做的事（令牌管理和账号登录除外）。
    "full": ("完全访问", "这个账号能用的全部接口（不含令牌管理与用户管理），用于自己的 Agent / MCP 客户端"),
}

ROUTES_BY_SCOPE = {
    "read": {
        "GET": (
            "/folders", "/folders/{folder_id}", "/folders/{folder_id}/feeds", "/folders/{folder_id}/entries",
            "/feeds", "/feeds/{feed_id}", "/feeds/{feed_id}/entries",
            "/feeds/{feed_id}/rss.xml", "/entries", "/entries/stats", "/entries/{entry_id}",
            "/design/assets/{key}.webp",
            "/reports", "/reports/{day}", "/reports/{day}/pdf", "/demand-radar", "/tool-topics",
            "/catalog/feeds", "/catalog/feeds/tags", "/catalog/feeds/{entry_id}",
        ),
    },
    "record": {
        "POST": ("/folders", "/feeds", "/feeds/{feed_id}/entries", "/catalog/feeds/{entry_id}/subscribe"),
        "PATCH": ("/folders/{folder_id}", "/feeds/{feed_id}"),
    },
    "channels": {
        "GET": ("/folders", "/feeds", "/feeds/{feed_id}", "/channels/design-sites", "/channel-modules",
                "/catalog/feeds", "/catalog/feeds/tags", "/catalog/feeds/{entry_id}"),
        "POST": ("/feeds", "/feeds/discover", "/feeds/preview", "/catalog/feeds/{entry_id}/subscribe"),
        "PATCH": ("/feeds/{feed_id}",),
    },
    "generate": {
        "GET": ("/createhub/tasks", "/createhub/tasks/{task_id}", "/createhub/tasks/{task_id}/video", "/desk", "/desk/{task_id}", "/pipelines", "/pipelines/{pipe_id}/runs"),
        "POST": (
            "/createhub/tasks", "/createhub/tasks/{task_id}/retry", "/reports/{day}/generate", "/demand-radar/generate",
            "/workbench/uploads", "/workbench/uploads/{upload_id}/video", "/pipelines/{pipe_id}/run",
        ),
        "PUT": ("/workbench/uploads/{upload_id}/files/{name}",),
    },
    "publish_read": {
        "GET": ("/articles", "/articles/{aid}", "/desk", "/desk/{task_id}", "/publish/log", "/accounts",
                # oss:private-begin
                "/publishhub/reports",
                # oss:private-end
                ),
    },
    "publish": {
        "POST": ("/articles", "/articles/{aid}/retry", "/desk/{task_id}/approve", "/desk/{task_id}/publish-now", "/desk/{task_id}/republish"),
    },
    "automation_read": {"GET": ("/automations",)},
    "automation_control": {"PUT": ("/automations/{automation_id}",)},
}
PATH_SCOPES: dict[tuple[str, str], set[str]] = {}
for scope, methods in ROUTES_BY_SCOPE.items():
    for method, paths in methods.items():
        for path in paths:
            PATH_SCOPES.setdefault((method, "/api" + path), set()).add(scope)

# 外部 PublishHub 代理（可选模块）的令牌白名单；开源版没有这个代理，表是空的。
PUBLISHHUB: dict[str, dict[str, tuple[str, ...]]] = {}
# oss:private-begin
PUBLISHHUB = {
    "publish_read": {
        "GET": ("platforms", "accounts", "jobs", "jobs/{job_id}", "metrics/capabilities",
                "metrics/overview", "metrics/works", "metrics/work/{work_id}/trend"),
    },
    "publish": {"POST": ("upload", "jobs", "targets/{target_id}/retry")},
}
# oss:private-end
PROXY_PATHS = [
    (method, path, scope, re.compile(re.sub(r"\\\{[a-z_]+\\\}", "[0-9]+", re.escape(path))))
    for scope, methods in PUBLISHHUB.items() for method, paths in methods.items() for path in paths
]
DISCOVERY = {"/api/integrations/api/catalog", "/api/integrations/api/openapi.json", "/api/integrations/api/mcp-tools"}
# MCP 入口对任何有效令牌开放：每个工具实际调的接口还要再过一遍令牌权限（services/hub_tools.py）。
MCP_PATH = "/api/mcp"
# 完全访问也碰不到的：发令牌、管用户、改登录（令牌不能自我繁殖或提权），以及 AI 助手自身（防递归烧钱）。
FULL_DENY_PREFIXES = ("/api/integrations/api/tokens", "/api/auth", "/api/agent")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def from_header(authorization: str | None) -> str | None:
    scheme, _, token = (authorization or "").partition(" ")
    return token if scheme.lower() == "bearer" and token.startswith(PREFIX) else None


def resolve(db: Session, token: str) -> tuple[User, frozenset[str]] | None:
    if len(token) != len(PREFIX) + 43:
        return None
    row = db.execute(
        select(IntegrationToken, User).join(User, User.id == IntegrationToken.user_id).where(
            IntegrationToken.token_hash == digest(token),
            IntegrationToken.expires_at > datetime.now(timezone.utc),
            User.is_active.is_(True),
            # 多用户（2026-12-05）：任何用户都能有令牌。令牌能做的 = 勾选的权限 ∩ 主人本来能做的
            # （api/auth.require_access 里两道都查），所以普通用户的「完全访问」碰不到管理员接口。
        )
    ).one_or_none()
    if row is None:
        return None
    credential, user = row
    return user, frozenset(credential.scopes.split())


def full_allows(method: str, path: str) -> bool:
    return not path.startswith(FULL_DENY_PREFIXES)


def allows(scopes: frozenset[str], method: str, path: str, proxy_path: str | None = None) -> bool:
    if method == "GET" and path in DISCOVERY:
        return True
    if path == MCP_PATH:
        return True
    if "full" in scopes and full_allows(method, path):
        return True
    if path == "/api/publishhub/{path:path}" or path == "/api/publishhub/{path}":
        return any(
            method == verb and scope in scopes and pattern.fullmatch(proxy_path or "")
            for verb, _, scope, pattern in PROXY_PATHS
        )
    return bool(PATH_SCOPES.get((method, path), set()) & scopes)


def app_routes(app) -> list[tuple[str, str, str, str]]:
    """应用里挂了业务权限检查的全部接口：(方法, 路径, 摘要, 标签)。"""
    out = []
    for route in getattr(app, "routes", []):
        path = getattr(route, "path", "")
        if not path.startswith("/api/") or path.startswith(FULL_DENY_PREFIXES) or path == MCP_PATH:
            continue
        if not getattr(route, "include_in_schema", True):
            continue
        summary = getattr(route, "summary", None) or (getattr(route, "name", "") or "").replace("_", " ")
        tags = getattr(route, "tags", None) or []
        tag = str(tags[0]) if tags else path.removeprefix("/api/").split("/", 1)[0]
        for method in sorted(getattr(route, "methods", None) or ()):
            if method in {"HEAD", "OPTIONS"}:
                continue
            out.append((method, path, summary, tag))
    return out


def catalog(scopes: frozenset[str], app=None, principal=None) -> list[dict]:
    """令牌（或会话）能调的接口清单。给了 principal 就再按他的能力层级过滤（普通用户看不到管理员接口）。"""
    routes = [
        (method, path, sorted(allowed & scopes))
        for (method, path), allowed in PATH_SCOPES.items() if allowed & scopes
    ]
    routes += [(method, f"/api/publishhub/{path}", [scope]) for method, path, scope, _ in PROXY_PATHS if scope in scopes]
    if "full" in scopes and app is not None:
        known = {(m, p) for m, p, _ in routes}
        routes += [(m, p, ["full"]) for m, p, _s, _t in app_routes(app) if (m, p) not in known]
    if principal is not None and not getattr(principal, "is_admin", False):
        from .auth import route_level
        routes = [(m, p, a) for m, p, a in routes
                  if not p.startswith("/api/publishhub/") and principal.can(route_level((m, p)))]
    info = {(m, p): (summary, tag) for m, p, summary, tag in app_routes(app)} if app is not None else {}
    return [
        {"method": method, "path": path, "scopes": allowed,
         "summary": info.get((method, path), ("", ""))[0],
         "tag": info.get((method, path), ("", ""))[1] or path.removeprefix("/api/").split("/", 1)[0]}
        for method, path, allowed in sorted(routes, key=lambda row: (row[1], row[0]))
    ]
