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
    "read": ("读取内容", "分组、订阅、文章、笔记、分组日报、需求雷达、选题和日报"),
    "read_all": ("全站只读", "当前账号可用的全部 GET 查询接口（含设置、偏好、模块、管线、统计等，绝不修改数据）"),
    "reader_write": ("阅读器操作", "标记已读/收藏、AI 摘要/翻译/页面版、抓取全文、划线笔记、分组与订阅排序、信息渠道模块"),
    "record": ("写入记录", "创建分组、订阅、笔记、配置分组日报，向外部推送订阅写入文章"),
    "channels": ("管理渠道", "查询/发现/添加/配置与排序分组、订阅渠道和信息渠道模块"),
    "settings": ("设置与界面配置", "读写个人界面偏好（主题/布局/快捷键），管理员可读写全站运行设置"),
    "generate": ("生成视频与内容", "提交视频、查看任务并触发日报、分组日报或雷达生成"),
    "publish_read": ("读取发布数据", "发布记录、作品指标、账号和任务进度"),
    "publish": ("提交发布", "提交视频发布以及知乎、CSDN 图文"),
    "automation_read": ("读取自动化", "查看本机任务和开关状态"),
    "automation_control": ("开关自动化", "启停本机自动化与 InfoHub 定时任务"),
    "ai_worker": ("外部 Agent 执行器", "让自己电脑上的 Codex / Claude Code 领取并完成本账号的 AI 任务（scripts/agent-runner）"),
    "plugins": ("插件", "读对外开放的插件数据、发起触发；管理员还能往插件推数据、领触发请求（外部信息工具接入）"),
    "write_safe": ("安全读写（不含删除与发布）", "当前账号可用的全部查询与非破坏性修改接口（禁止 DELETE 删除和对外发布）"),
    # 2026-12-03：InfoHub 的每个接口都能给外部 Agent 用。完全访问 = 当前账号能用的全部接口（令牌管理和账号登录除外）。
    "full": ("完全访问", "这个账号能用的全部接口（不含令牌管理与用户管理），用于完全信任的 Agent / MCP 客户端"),
}

# 每个权限档最低需要的账号能力层级（只用于向网页展示适合当前用户的权限选项；实际执行由 route_level 双重把关）。
SCOPE_MIN_LEVEL: dict[str, str] = {
    "read": "user",
    "read_all": "user",
    "reader_write": "user",
    "record": "user",
    "channels": "user",
    "settings": "user",
    "generate": "user",
    "write_safe": "user",
    "full": "user",
    "ai_worker": "user",
    "plugins": "user",
    "publish_read": "creator",
    "publish": "creator",
    "automation_read": "admin",
    "automation_control": "admin",
}

ROUTES_BY_SCOPE = {
    "read": {
        "GET": (
            "/folders", "/folders/{folder_id}", "/folders/{folder_id}/feeds", "/folders/{folder_id}/entries",
            "/folders/{folder_id}/digests", "/folder-digests", "/folder-digests/{digest_id}",
            "/notes", "/entries/{entry_id}/notes",
            "/feeds", "/feeds/{feed_id}", "/feeds/{feed_id}/entries",
            "/feeds/{feed_id}/rss.xml", "/entries", "/entries/stats", "/entries/{entry_id}",
            "/design/assets/{key}.webp",
            "/reports", "/reports/{day}", "/reports/{day}/pdf", "/demand-radar", "/tool-topics",
            "/plugins", "/plugins/{plugin_id}", "/plugins/{plugin_id}/items",
            "/catalog/feeds", "/catalog/feeds/tags", "/catalog/feeds/{entry_id}",
            "/channel-modules",
        ),
    },
    "reader_write": {
        "GET": (
            "/notes", "/entries/{entry_id}/notes", "/channel-modules",
            "/folders", "/feeds", "/entries", "/entries/stats", "/entries/{entry_id}",
        ),
        "POST": (
            "/entries/mark-read", "/entries/mark-all-read",
            "/entries/{entry_id}/fetch-content", "/entries/{entry_id}/ai-page",
            "/entries/{entry_id}/summarize", "/entries/{entry_id}/translate",
            "/entries/{entry_id}/notes",
            "/feeds/reorder", "/folders/reorder", "/channel-modules",
        ),
        "PATCH": ("/entries/{entry_id}", "/notes/{note_id}", "/channel-modules/{module_id}"),
        "DELETE": ("/notes/{note_id}",),
    },
    "record": {
        "POST": ("/folders", "/feeds", "/feeds/{feed_id}/entries", "/catalog/feeds/{entry_id}/subscribe", "/entries/{entry_id}/notes"),
        "PATCH": ("/folders/{folder_id}", "/feeds/{feed_id}", "/notes/{note_id}"),
        "DELETE": ("/notes/{note_id}",),
    },
    "channels": {
        "GET": ("/folders", "/feeds", "/feeds/{feed_id}", "/channels/design-sites", "/channel-modules",
                "/catalog/feeds", "/catalog/feeds/tags", "/catalog/feeds/{entry_id}"),
        "POST": (
            "/feeds", "/feeds/discover", "/feeds/preview", "/feeds/reorder",
            "/folders", "/folders/reorder", "/channel-modules",
            "/catalog/feeds/{entry_id}/subscribe",
        ),
        "PATCH": ("/feeds/{feed_id}", "/folders/{folder_id}", "/channel-modules/{module_id}"),
    },
    "settings": {
        "GET": ("/preferences", "/settings", "/config", "/setup/status"),
        "PUT": ("/preferences", "/settings"),
        "PATCH": ("/preferences",),
    },
    "generate": {
        "GET": ("/createhub/tasks", "/createhub/tasks/{task_id}", "/createhub/tasks/{task_id}/video", "/desk", "/desk/{task_id}", "/pipelines", "/pipelines/{pipe_id}/runs"),
        "POST": (
            "/createhub/tasks", "/createhub/tasks/{task_id}/retry", "/reports/{day}/generate", "/demand-radar/generate",
            "/folders/{folder_id}/digests/generate",
            "/workbench/uploads", "/workbench/uploads/{upload_id}/video", "/pipelines/{pipe_id}/run",
        ),
        "PUT": ("/workbench/uploads/{upload_id}/files/{name}",),
    },
    "publish_read": {
        "GET": ("/articles", "/articles/{aid}", "/desk", "/desk/{task_id}", "/publish/log", "/accounts",
                "/publishhub/reports",
                ),
    },
    "publish": {
        "POST": ("/articles", "/articles/{aid}/retry", "/desk/{task_id}/approve", "/desk/{task_id}/publish-now", "/desk/{task_id}/republish"),
    },
    "ai_worker": {
        "GET": ("/ai/jobs/next", "/ai/jobs"),
        "POST": ("/ai/jobs/{job_id}/result", "/ai/jobs/{job_id}/fail", "/ai/jobs/{job_id}/lease"),
    },
    "plugins": {
        "GET": ("/plugins", "/plugins/{plugin_id}", "/plugins/{plugin_id}/items", "/plugins/{plugin_id}/requests",
                "/plugins/{plugin_id}/requests/next"),
        "POST": ("/plugins/{plugin_id}/items", "/plugins/{plugin_id}/trigger", "/plugins/requests/{request_id}/result"),
        "DELETE": ("/plugins/{plugin_id}/items/{key}",),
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
DISCOVERY = {"/api/integrations/api/catalog", "/api/integrations/api/openapi.json", "/api/integrations/api/mcp-tools"}
# MCP 入口对任何有效令牌开放：每个工具实际调的接口还要再过一遍令牌权限（services/hub_tools.py）。
MCP_PATH = "/api/mcp"
# 完全访问也碰不到的：发令牌、管用户、改登录（令牌不能自我繁殖或提权），以及 AI 助手自身（防递归烧钱）。
FULL_DENY_PREFIXES = ("/api/integrations/api/tokens", "/api/auth", "/api/agent")
# 「安全读写」额外禁止对外发布动作（无论方法是否为 DELETE）。
PUBLISH_MUTATING: frozenset[tuple[str, str]] = frozenset(
    (method, "/api" + path)
    for method, paths in ROUTES_BY_SCOPE["publish"].items()
    for path in paths
)
PUBLISH_MUTATING_PREFIXES = ("/api/publish/", "/api/publishhub/")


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


def read_all_allows(method: str, path: str) -> bool:
    return method == "GET" and full_allows(method, path)


def write_safe_allows(method: str, path: str) -> bool:
    if not full_allows(method, path):
        return False
    if method == "GET":
        return True
    if method == "DELETE":
        return False
    if (method, path) in PUBLISH_MUTATING or path.startswith(PUBLISH_MUTATING_PREFIXES):
        return False
    return True


def _proxy_match(method: str, proxy_path: str | None, *, allowed_scopes: frozenset[str] | None = None, read_only: bool = False) -> bool:
    for verb, _, scope, pattern in PROXY_PATHS:
        if method != verb:
            continue
        if read_only and verb != "GET":
            continue
        if allowed_scopes is not None and scope not in allowed_scopes:
            continue
        if pattern.fullmatch(proxy_path or ""):
            return True
    return False


def allows(scopes: frozenset[str], method: str, path: str, proxy_path: str | None = None) -> bool:
    if method == "GET" and path in DISCOVERY:
        return True
    if path == MCP_PATH:
        return True
    is_proxy = path in {"/api/publishhub/{path:path}", "/api/publishhub/{path}"}
    if "full" in scopes and full_allows(method, path):
        return True
    if "write_safe" in scopes:
        if is_proxy:
            if _proxy_match(method, proxy_path, read_only=True):
                return True
        elif write_safe_allows(method, path):
            return True
    if "read_all" in scopes:
        if is_proxy:
            if _proxy_match(method, proxy_path, read_only=True):
                return True
        elif read_all_allows(method, path):
            return True
    if is_proxy:
        return _proxy_match(method, proxy_path, allowed_scopes=scopes)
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


def visible_scopes(principal=None) -> list[str]:
    """哪些权限档应该在发令牌页面展示给当前用户（按账号层级过滤）。"""
    if principal is None or getattr(principal, "is_admin", False):
        return list(SCOPES.keys())
    return [key for key in SCOPES if principal.can(SCOPE_MIN_LEVEL.get(key, "user"))]


def catalog(scopes: frozenset[str], app=None, principal=None) -> list[dict]:
    """令牌（或会话）能调的接口清单。给了 principal 就再按他的能力层级过滤（普通用户看不到管理员接口）。"""
    by_key: dict[tuple[str, str], set[str]] = {}

    def add(method: str, path: str, tags: set[str]) -> None:
        by_key.setdefault((method, path), set()).update(tags)

    for (method, path), allowed in PATH_SCOPES.items():
        hit = allowed & scopes
        if hit:
            add(method, path, set(hit))
    for method, path, scope, _ in PROXY_PATHS:
        full_path = f"/api/publishhub/{path}"
        if scope in scopes:
            add(method, full_path, {scope})
        if method == "GET" and ("read_all" in scopes or "write_safe" in scopes):
            add(method, full_path, ({s for s in ("read_all", "write_safe") if s in scopes}))

    if app is not None:
        for m, p, _s, _t in app_routes(app):
            if "full" in scopes and full_allows(m, p):
                add(m, p, {"full"})
            if "write_safe" in scopes and write_safe_allows(m, p):
                add(m, p, {"write_safe"})
            if "read_all" in scopes and read_all_allows(m, p):
                add(m, p, {"read_all"})

    routes = [(m, p, sorted(tags)) for (m, p), tags in by_key.items()]
    # 插件（2026-12-06）：关着、或没对外开放的插件，接口不进令牌的目录（app/plugins.gate 也会拦）。
    from .. import plugins
    routes = [(m, p, a) for m, p, a in routes if not plugins.hidden_for_tokens(p)]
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
