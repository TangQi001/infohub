"""插件（2026-12-06）：需求雷达、自动化、日报这类「信息工具」做成可开关、可对外开放的插件。

一个插件 = 一组接口 + 一个展示页面 + 两个开关：
- 启用：关掉后它的接口统一 404、后台任务跳过、侧栏和 MCP 都不出现。不用重启。
- 对外开放：打开后 API 令牌 / MCP 才能碰它的接口（plugin_read / plugin_action / call_api）；
  网页上登录的人只看「启用」。

两种插件：
- 内置插件：这个目录下每个 .py 文件导出一个 `PLUGIN = Plugin(...)`（自动发现），接口和后台任务是现有代码。
- 数据插件（custom）：管理员在网页上建，只有一个 HTML 页面 + 通用的数据条目 / 触发请求（api/plugins.py），
  外部工具用令牌往里推数据、领触发请求。

开关存在 plugins 表（models.PluginState）；没有那一行就用插件的默认值。每个进程缓存 10 秒。
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import pkgutil
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

LEVELS = ("user", "creator", "admin")


@dataclass(frozen=True)
class Action:
    method: str
    path: str
    description: str


@dataclass(frozen=True)
class Plugin:
    id: str
    name: str
    description: str
    icon: str = "🧩"
    # 谁能看到、用到：user 任何登录用户 / creator 创作者 / admin 管理员
    level: str = "admin"
    # 依赖：ai（要配模型或外部 Agent）、browser（浏览器容器）、host（宿主机上的执行器脚本）、external（外部服务）
    requires: tuple[str, ...] = ()
    # 这个插件的接口（模块里的 router），按模块名延迟导入；文件不在 = 插件没装。
    router_modules: tuple[str, ...] = ()
    # 归它管的接口路径前缀（带 /api）：关掉后 404，没对外开放时令牌请求 404。
    prefixes: tuple[str, ...] = ()
    # 后台任务的 id（worker.py 里 scheduler 的 job id），关掉后跳过。
    worker_jobs: tuple[str, ...] = ()
    # 前端页面：内置视图的 id（demand-radar / automations / report / pain …）；None = 没有独立页面。
    page: str | None = None
    # 设置中心里它的设置在哪：(模块, 页签)
    settings: tuple[str, str] | None = None
    # MCP plugin_read 读的接口（GET，带 /api）；None = 没有可读的数据。
    read_path: str | None = None
    actions: dict[str, Action] = field(default_factory=dict)
    # 没有开关记录时默认开不开；可以是函数（看配置判断，比如外部服务地址填了没有）。
    default_enabled: bool | Callable[[], bool] = True
    # 说明：对外开放时给外部 Agent 看的提示。
    usage: str = ""

    def default_on(self) -> bool:
        value = self.default_enabled
        try:
            return bool(value() if callable(value) else value)
        except Exception:  # noqa: BLE001 - 判断失败当没装
            logger.exception("plugin %s default_enabled check failed", self.id)
            return False


# ------------------------------------------------------------------ 发现
_REGISTRY: dict[str, Plugin] | None = None


def registry() -> dict[str, Plugin]:
    """这个目录下所有插件清单（按文件名排序；同名以先发现的为准）。"""
    global _REGISTRY
    if _REGISTRY is None:
        found: dict[str, Plugin] = {}
        for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
            if info.name.startswith("_"):
                continue
            try:
                module = importlib.import_module(f"{__name__}.{info.name}")
            except Exception:  # noqa: BLE001 - 一个插件坏了不该拖垮整站
                logger.exception("plugin module %s failed to import, skipped", info.name)
                continue
            plugin = getattr(module, "PLUGIN", None)
            if isinstance(plugin, Plugin) and plugin.id not in found:
                found[plugin.id] = plugin
        _REGISTRY = dict(sorted(found.items(), key=lambda kv: ORDER.index(kv[0]) if kv[0] in ORDER else len(ORDER)))
    return _REGISTRY


# 侧栏、设置里的顺序
ORDER = ("daily_report", "pain_radar", "demand_radar", "automations", "tool_topics", "change_reports", "telegram_summary", "publishhub", "buddy", "beatreel")


def routers() -> list[tuple[str, Any]]:
    """所有已装插件的 router：(插件 id, router)。模块文件不在就跳过（插件没装）。"""
    out = []
    for plugin in registry().values():
        for name in plugin.router_modules:
            try:
                module = importlib.import_module(name)
            except ModuleNotFoundError as exc:
                if exc.name != name:
                    raise
                logger.info("plugin %s: %s not installed, skipped", plugin.id, name)
                continue
            out.append((plugin.id, module.router))
    return out


def installed(plugin: Plugin) -> bool:
    for name in plugin.router_modules:
        if importlib.util.find_spec(name) is None:
            return False
    return True


# ------------------------------------------------------------------ 开关
_CACHE: tuple[float, dict[str, dict]] | None = None
CACHE_SECONDS = 10.0


def invalidate() -> None:
    global _CACHE
    _CACHE = None


def _rows(db: Session | None) -> dict[str, dict]:
    global _CACHE
    if _CACHE is not None and time.monotonic() - _CACHE[0] < CACHE_SECONDS:
        return _CACHE[1]
    from ..models import PluginState

    def read(s: Session) -> dict[str, dict]:
        out = {}
        for row in s.scalars(select(PluginState)):
            try:
                config = json.loads(row.config or "{}")
            except ValueError:
                config = {}
            out[row.id] = {"enabled": bool(row.enabled), "exposed": bool(row.exposed), "config": config,
                           "custom": bool(row.custom), "name": row.name, "description": row.description,
                           "icon": row.icon, "level": row.level}
        return out

    if db is not None:
        data = read(db)
    else:
        from ..db import session_scope
        with session_scope() as s:
            data = read(s)
    _CACHE = (time.monotonic(), data)
    return data


def state(plugin_id: str, db: Session | None = None) -> dict:
    """{"enabled", "exposed", "config"}：有记录用记录，没有用插件默认值。不认识的 id 当关着。"""
    rows = _rows(db)
    row = rows.get(plugin_id)
    plugin = registry().get(plugin_id)
    if row is not None:
        return row
    if plugin is None:
        return {"enabled": False, "exposed": False, "config": {}}
    return {"enabled": plugin.default_on() and installed(plugin), "exposed": False, "config": {}}


def enabled(plugin_id: str, db: Session | None = None) -> bool:
    return bool(state(plugin_id, db)["enabled"])


def config(plugin_id: str, db: Session | None = None) -> dict:
    return dict(state(plugin_id, db).get("config") or {})


def gated(plugin_id: str, fn: Callable[[], Any]) -> Callable[[], Any]:
    """worker 用：插件关着就跳过这一轮。"""
    def run(*args, **kwargs):
        try:
            on = enabled(plugin_id)
        except Exception:  # noqa: BLE001 - 读不到开关时照旧跑，别因为插件表出问题停掉老功能
            logger.exception("plugin state for %s unreadable; running %s anyway", plugin_id, fn.__name__)
            on = True
        if on:
            return fn(*args, **kwargs)
        return None
    run.__name__ = getattr(fn, "__name__", "job")
    return run


def owner_of(path: str) -> Plugin | None:
    """接口路径（路由模板或实际路径，带 /api）归哪个插件管。最长前缀优先。"""
    best: tuple[int, Plugin] | None = None
    for plugin in registry().values():
        for prefix in plugin.prefixes:
            if path == prefix or path.startswith(prefix.rstrip("/") + "/"):
                if best is None or len(prefix) > best[0]:
                    best = (len(prefix), plugin)
    return best[1] if best else None


def is_token_request(request: Request) -> bool:
    return getattr(request.state, "integration_scopes", None) is not None


def gate(request: Request) -> None:
    """挂在所有 /api 路由上：关着的插件 404；令牌请求碰没对外开放的插件也 404。"""
    plugin = owner_of(request.url.path)
    if plugin is None:
        return
    try:
        st = state(plugin.id)
    except SQLAlchemyError as exc:
        # 插件表读不到（数据库挂了 / 还没建表）：不在这里拦，接口自己访问数据库时会照常报错。
        logger.warning("plugin state for %s unreadable; not gating: %s", plugin.id, type(exc).__name__)
        return
    if not st["enabled"]:
        raise HTTPException(404, f"插件「{plugin.name}」没有启用（设置 → 系统 → 插件）")
    if is_token_request(request) and not st["exposed"]:
        raise HTTPException(404, f"插件「{plugin.name}」没有对外开放（设置 → 系统 → 插件 → 对外开放）")


def hidden_for_tokens(path: str) -> bool:
    """令牌的接口目录里藏掉它吗：插件关着、或没对外开放。"""
    plugin = owner_of(path)
    if plugin is None:
        return False
    try:
        st = state(plugin.id)
    except SQLAlchemyError:
        return False
    return not (st["enabled"] and st["exposed"])


def level_ok(level: str, principal) -> bool:
    if principal is None:
        return False
    if getattr(principal, "is_admin", False):
        return True
    if level == "user":
        return True
    return level == "creator" and bool(getattr(principal, "creator", False))


SEEDED_KEY = "plugins_seeded"


def seed(db: Session) -> None:
    """只跑一次。老站点（已经有文章）升级上来：已装的内置插件全部记成启用且对外开放，
    和升级前一样（以前这些接口一直开着，令牌也能按权限访问）。新装的站点什么都不写，用各插件的默认值。"""
    from ..models import AppSetting, Entry, PluginState

    if db.get(AppSetting, SEEDED_KEY) is not None:
        return
    existing = db.scalar(select(Entry.id).limit(1)) is not None
    if existing and db.scalar(select(PluginState.id).limit(1)) is None:
        for plugin in registry().values():
            if installed(plugin):
                db.add(PluginState(id=plugin.id, enabled=True, exposed=True, config="{}"))
        logger.info("plugins seeded for an existing deployment: %s", list(registry()))
    db.add(AppSetting(key=SEEDED_KEY, value="1"))
    db.flush()
    invalidate()
