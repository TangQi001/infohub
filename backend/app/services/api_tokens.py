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
}

ROUTES_BY_SCOPE = {
    "read": {
        "GET": (
            "/folders", "/folders/{folder_id}", "/folders/{folder_id}/feeds", "/folders/{folder_id}/entries",
            "/feeds", "/feeds/{feed_id}", "/feeds/{feed_id}/entries",
            "/feeds/{feed_id}/rss.xml", "/entries", "/entries/stats", "/entries/{entry_id}",
            "/design/assets/{key}.webp",
            "/reports", "/reports/{day}", "/reports/{day}/pdf", "/demand-radar", "/tool-topics",
        ),
    },
    "record": {
        "POST": ("/folders", "/feeds", "/feeds/{feed_id}/entries"),
        "PATCH": ("/folders/{folder_id}", "/feeds/{feed_id}"),
    },
    "channels": {
        "GET": ("/folders", "/feeds", "/feeds/{feed_id}", "/channels/design-sites", "/channel-modules"),
        "POST": ("/feeds", "/feeds/discover"),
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
        "GET": ("/articles", "/articles/{aid}", "/desk", "/desk/{task_id}", "/publish/log", "/publishhub/reports", "/accounts"),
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

PUBLISHHUB = {
    "publish_read": {
        "GET": ("platforms", "accounts", "jobs", "jobs/{job_id}", "metrics/capabilities",
                "metrics/overview", "metrics/works", "metrics/work/{work_id}/trend"),
    },
    "publish": {"POST": ("upload", "jobs", "targets/{target_id}/retry")},
}
PROXY_PATHS = [
    (method, path, scope, re.compile(re.sub(r"\\\{[a-z_]+\\\}", "[0-9]+", re.escape(path))))
    for scope, methods in PUBLISHHUB.items() for method, paths in methods.items() for path in paths
]
DISCOVERY = {"/api/integrations/api/catalog", "/api/integrations/api/openapi.json"}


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
            User.role == "admin",
        )
    ).one_or_none()
    if row is None:
        return None
    credential, user = row
    return user, frozenset(credential.scopes.split())


def allows(scopes: frozenset[str], method: str, path: str, proxy_path: str | None = None) -> bool:
    if method == "GET" and path in DISCOVERY:
        return True
    if path == "/api/publishhub/{path:path}" or path == "/api/publishhub/{path}":
        return any(
            method == verb and scope in scopes and pattern.fullmatch(proxy_path or "")
            for verb, _, scope, pattern in PROXY_PATHS
        )
    return bool(PATH_SCOPES.get((method, path), set()) & scopes)


def catalog(scopes: frozenset[str]) -> list[dict]:
    routes = [
        (method, path, sorted(allowed & scopes))
        for (method, path), allowed in PATH_SCOPES.items() if allowed & scopes
    ]
    routes += [(method, f"/api/publishhub/{path}", [scope]) for method, path, scope, _ in PROXY_PATHS if scope in scopes]
    return [
        {"method": method, "path": path, "scopes": allowed}
        for method, path, allowed in sorted(routes, key=lambda row: (row[2], row[1], row[0]))
    ]
