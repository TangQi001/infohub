"""InfoHub 的工具注册表：MCP 服务（api/mcp.py）和网页右侧的 AI 助手（api/agent.py）共用这一份（2026-12-03）。

每个工具最后都是调一次 InfoHub 自己的 HTTP 接口（回环到本进程的 uvicorn），带着调用者自己的凭据：
网页里是登录 cookie，MCP 客户端是它的 API 令牌。所以权限一处说了算——令牌没勾「管理渠道」，
MCP 里的 add_feed 照样 403，不用在这里再写一遍权限表。

工具分两层：
* 常用动作写成专门的工具（找订阅源、订阅、建分组、批量移动、读文章……），参数和返回都精简过，模型好用；
* 剩下的接口靠 list_api_endpoints + call_api 两个通用工具全部够得着——「InfoHub 的所有接口都能给 Agent 用」。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from . import api_tokens

SELF_URL = os.environ.get("INFOHUB_SELF_URL", "http://127.0.0.1:8000").rstrip("/")
MAX_RESULT_CHARS = 14_000
# 通用 call_api 也不能碰的：发令牌、登录与用户、MCP 和助手自身（防递归）。
CALL_DENY_PREFIXES = (*api_tokens.FULL_DENY_PREFIXES, api_tokens.MCP_PATH)
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


class Caller:
    """用调用者自己的凭据回调本进程的接口。"""

    def __init__(self, *, authorization: str | None = None, cookie: str | None = None, timeout: float = 120.0):
        self.headers: dict[str, str] = {"X-InfoHub-Agent": "1"}
        if authorization:
            self.headers["Authorization"] = authorization
        if cookie:
            self.headers["Cookie"] = cookie
        self.timeout = timeout
        # 这一轮里改过数据没有：网页据此决定要不要刷新侧栏。
        self.mutated = False

    def request(self, method: str, path: str, *, params: dict | None = None, body: Any = None) -> Any:
        method = method.upper()
        params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        try:
            with httpx.Client(base_url=SELF_URL, timeout=self.timeout, headers=self.headers) as client:
                resp = client.request(method, path, params=params, json=body if method in MUTATING else None)
        except httpx.HTTPError as exc:
            return {"error": f"接口调用失败：{type(exc).__name__}: {exc}"}
        if method in MUTATING and resp.status_code < 400:
            self.mutated = True
        if resp.status_code == 204:
            return {"ok": True}
        ctype = resp.headers.get("content-type", "")
        if "application/json" in ctype:
            try:
                data = resp.json()
            except ValueError:
                data = resp.text
        elif ctype.startswith("text/"):
            data = resp.text[:MAX_RESULT_CHARS]
        else:
            data = {"content_type": ctype, "bytes": len(resp.content), "note": "二进制内容，未返回"}
        if resp.status_code >= 400:
            detail = data.get("detail") if isinstance(data, dict) else data
            return {"error": detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)[:2000],
                    "status": resp.status_code}
        return data


@dataclass(frozen=True)
class HubTool:
    name: str
    title: str
    description: str
    params: dict
    # 有其中任一权限的令牌才在 MCP 里看得到这个工具（实际放不放行还是由接口自己的权限检查决定）。
    scopes: tuple[str, ...]
    run: Callable[[Caller, dict], Any]
    destructive: bool = False
    read_only: bool = False
    extra: dict = field(default_factory=dict)
    # 多用户（2026-12-05）：谁能看到这个工具。user = 任何登录用户（阅读器），creator = 创作者会员，admin = 管理员。
    level: str = "user"

    def schema(self) -> dict:
        return {"type": "object", "properties": self.params.get("properties", {}),
                "required": self.params.get("required", []), "additionalProperties": False}

    def describe(self) -> dict:
        return {"name": self.name, "title": self.title, "description": self.description, "inputSchema": self.schema(),
                "scopes": list(self.scopes), "level": self.level, "destructive": self.destructive, "readOnly": self.read_only}


def _obj(properties: dict, required: list[str] | None = None) -> dict:
    return {"properties": properties, "required": required or []}


S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}


def _clip(text: str | None, n: int) -> str | None:
    if not text:
        return text
    return text if len(text) <= n else text[:n] + "…"


def _slim_feed(f: dict) -> dict:
    return {k: f.get(k) for k in ("id", "kind", "title", "external_id", "folder", "is_active", "unread", "last_error",
                                  "module_id") if k in f}


def _slim_entry(e: dict, text: int = 0) -> dict:
    out = {k: e.get(k) for k in ("id", "feed_id", "feed_title", "title", "title_translated", "url", "published_at",
                                 "is_read", "is_starred", "pain_score") if k in e}
    if e.get("summary"):
        out["summary"] = _clip(e["summary"], 600)
    if text:
        out["content_text"] = _clip(e.get("page_content_text") or e.get("content_text") or "", text)
    return out


# ---------------------------------------------------------------- 工具实现
def _search_catalog(c: Caller, a: dict) -> Any:
    data = c.request("GET", "/api/catalog/feeds", params={
        "q": a.get("query", ""), "tag": a.get("tag"), "lang": a.get("lang"), "type": a.get("type"),
        "limit": min(int(a.get("limit") or 12), 40),
    })
    if "error" in data:
        return data
    items = [{
        "id": e["id"], "title": e["title"], "type": e["type"], "feed_url": e.get("feed_url"),
        "site": e.get("site"), "tags": e.get("tags", [])[:5], "lang": e.get("lang"),
        "description": _clip(e.get("description"), 160), "subscribed": e.get("subscribed"),
        **({"route": e["route"], "required_params": e.get("required"), "params": e.get("params")} if e["type"] == "rsshub" else {}),
    } for e in data["items"]]
    return {"total": data["total"], "items": items}


def _subscribe_catalog(c: Caller, a: dict) -> Any:
    return c.request("POST", f"/api/catalog/feeds/{a['entry_id']}/subscribe", body={
        "folder": a.get("folder"), "title": a.get("title"), "params": a.get("params") or {},
    })


def _add_feed(c: Caller, a: dict) -> Any:
    out = c.request("POST", "/api/feeds", body={
        "kind": a.get("kind") or "rss", "external_id": a["url"], "title": a.get("title"), "folder": a.get("folder"),
    })
    return _slim_feed(out) if isinstance(out, dict) and "id" in out else out


def _discover(c: Caller, a: dict) -> Any:
    return c.request("POST", "/api/feeds/discover", body={"url": a["url"]})


def _list_folders(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/folders")
    if isinstance(out, list):
        return [{k: f.get(k) for k in ("id", "name", "icon", "feed_count", "daily_digest_enabled", "daily_digest_hour")} for f in out]
    return out


def _create_folder(c: Caller, a: dict) -> Any:
    body: dict[str, Any] = {"name": a["name"], "icon": a.get("icon") or ""}
    if a.get("daily_digest_enabled") is not None:
        body["daily_digest_enabled"] = bool(a["daily_digest_enabled"])
    if a.get("daily_digest_hour") is not None:
        body["daily_digest_hour"] = int(a["daily_digest_hour"])
    return c.request("POST", "/api/folders", body=body)


def _update_folder(c: Caller, a: dict) -> Any:
    body = {k: a[k] for k in ("name", "icon", "daily_digest_enabled", "daily_digest_hour") if a.get(k) is not None}
    return c.request("PATCH", f"/api/folders/{int(a['folder_id'])}", body=body)


def _list_feeds(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/feeds")
    if not isinstance(out, list):
        return out
    rows = [f for f in out if f.get("external_id") != "__seeded__"]
    if a.get("kind"):
        rows = [f for f in rows if f.get("kind") == a["kind"]]
    if "folder" in a and a["folder"] is not None:
        want = a["folder"] or None
        rows = [f for f in rows if (f.get("folder") or None) == want]
    if a.get("only_errors"):
        rows = [f for f in rows if f.get("last_error")]
    q = (a.get("query") or "").strip().lower()
    if q:
        rows = [f for f in rows if q in (f.get("title") or "").lower() or q in (f.get("external_id") or "").lower()]
    limit = min(int(a.get("limit") or 200), 500)
    return {"total": len(rows), "feeds": [_slim_feed(f) for f in rows[:limit]]}


def _update_feed(c: Caller, a: dict) -> Any:
    body = {k: a[k] for k in ("title", "folder", "is_active", "ai_page_enabled", "pain_scan", "icon") if k in a}
    out = c.request("PATCH", f"/api/feeds/{int(a['feed_id'])}", body=body)
    return _slim_feed(out) if isinstance(out, dict) and "id" in out else out


def _move_feeds(c: Caller, a: dict) -> Any:
    done, failed = [], []
    for fid in a.get("feed_ids") or []:
        out = c.request("PATCH", f"/api/feeds/{int(fid)}", body={"folder": a.get("folder") or ""})
        (failed if isinstance(out, dict) and "error" in out else done).append(
            {"id": fid, **({"error": out["error"]} if isinstance(out, dict) and "error" in out else {})})
    return {"moved": len(done), "folder": a.get("folder") or "（未分组）", "failed": failed}


def _delete_feed(c: Caller, a: dict) -> Any:
    return c.request("DELETE", f"/api/feeds/{int(a['feed_id'])}")


def _list_entries(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/entries", params={
        "feed_id": a.get("feed_id"), "folder": a.get("folder"), "search": a.get("search"),
        "unread_only": "true" if a.get("unread_only") else None, "starred_only": "true" if a.get("starred_only") else None,
        "limit": min(int(a.get("limit") or 20), 60),
    })
    return [_slim_entry(e) for e in out] if isinstance(out, list) else out


def _get_entry(c: Caller, a: dict) -> Any:
    out = c.request("GET", f"/api/entries/{int(a['entry_id'])}")
    return _slim_entry(out, text=int(a.get("max_chars") or 6000)) if isinstance(out, dict) and "id" in out else out


def _entry_action(action: str) -> Callable[[Caller, dict], Any]:
    def run(c: Caller, a: dict) -> Any:
        out = c.request("POST", f"/api/entries/{int(a['entry_id'])}/{action}")
        if isinstance(out, dict) and "id" in out:
            return _slim_entry(out, text=2000)
        return out
    return run


def _mark_entries(c: Caller, a: dict) -> Any:
    ids = [int(x) for x in a.get("entry_ids") or []]
    out = []
    for eid in ids:
        body = {k: a[k] for k in ("is_read", "is_starred") if k in a}
        r = c.request("PATCH", f"/api/entries/{eid}", body=body)
        out.append({"id": eid, "ok": not (isinstance(r, dict) and "error" in r)})
    return {"updated": sum(1 for r in out if r["ok"]), "results": out}


def _list_reports(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/reports")
    if isinstance(out, list):
        return [{k: r.get(k) for k in ("date", "status", "headline", "entry_count", "generated_at", "error")} for r in out[: int(a.get("limit") or 14)]]
    return out


def _get_report(c: Caller, a: dict) -> Any:
    return c.request("GET", f"/api/reports/{a['day']}")


def _list_endpoints(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/integrations/api/catalog")
    if not isinstance(out, dict) or "endpoints" not in out:
        return out
    q = (a.get("keyword") or "").strip().lower()
    rows = [e for e in out["endpoints"] if not q or q in (e["path"] + " " + e.get("summary", "") + " " + e.get("tag", "")).lower()]
    rows = [e for e in rows if not e["path"].startswith(CALL_DENY_PREFIXES)]
    return {"total": len(rows), "endpoints": [
        {"method": e["method"], "path": e["path"], "summary": e.get("summary", ""), "tag": e.get("tag", "")} for e in rows[:80]
    ], "hint": "参数和请求体的详细结构见 GET /api/integrations/api/openapi.json；也可以直接 call_api 试，错误信息会说明缺什么。"}


def _call_api(c: Caller, a: dict) -> Any:
    method = str(a.get("method") or "GET").upper()
    path = "/" + str(a.get("path") or "").lstrip("/")
    if not path.startswith("/api/"):
        path = "/api" + path
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        return {"error": "method 只能是 GET / POST / PUT / PATCH / DELETE"}
    if path.startswith(CALL_DENY_PREFIXES) or ".." in path:
        return {"error": "这个接口不对 Agent 开放（令牌管理、登录与用户、MCP 和助手自身）"}
    out = c.request(method, path, params=a.get("query") or None, body=a.get("body"))
    text = json.dumps(out, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        return {"truncated": True, "chars": len(text), "preview": text[:MAX_RESULT_CHARS]}
    return out


def _slim_task(t: dict) -> dict:
    return {k: t.get(k) for k in ("id", "kind", "title", "status", "error", "created_at", "finished_at",
                                  "desk_status", "targets", "published") if k in t}


def _list_create_tasks(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/createhub/tasks", params={"limit": min(int(a.get("limit") or 20), 100)})
    return [_slim_task(t) for t in out] if isinstance(out, list) else out


def _get_create_task(c: Caller, a: dict) -> Any:
    return c.request("GET", f"/api/createhub/tasks/{int(a['task_id'])}")


def _list_desk(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/desk", params={"view": a.get("view") or "review", "limit": min(int(a.get("limit") or 30), 100)})
    if isinstance(out, dict) and "items" in out:
        return {"views": out.get("views"), "items": [_slim_task(t) for t in out["items"]]}
    return out


def _approve_desk(c: Caller, a: dict) -> Any:
    body = {"publish": bool(a.get("publish", True))}
    if a.get("targets"):
        body["targets"] = a["targets"]
    out = c.request("POST", f"/api/desk/{int(a['task_id'])}/approve", body=body)
    return _slim_task(out) if isinstance(out, dict) and "id" in out else out


def _list_accounts(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/accounts")
    if isinstance(out, dict) and isinstance(out.get("accounts"), list):
        return [{k: x.get(k) for k in ("id", "platform", "key", "name", "logged_in", "is_default") if k in x}
                for x in out["accounts"]]
    return out


def _list_publish_log(c: Caller, a: dict) -> Any:
    return c.request("GET", "/api/publish/log", params={"limit": min(int(a.get("limit") or 30), 100)})


def _list_notes(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/notes", params={
        "entry_id": a.get("entry_id"),
        "color": a.get("color"),
        "search": a.get("search"),
        "limit": min(int(a.get("limit") or 30), 100),
    })
    if isinstance(out, list):
        return [{k: n.get(k) for k in ("id", "entry_id", "entry_title", "entry_title_translated", "feed_title",
                                       "folder", "quote", "note", "color", "created_at") if k in n} for n in out]
    return out


def _create_note(c: Caller, a: dict) -> Any:
    return c.request("POST", f"/api/entries/{int(a['entry_id'])}/notes", body={
        "quote": a["quote"],
        "note": a.get("note") or "",
        "color": a.get("color") or "yellow",
        "reading_mode": a.get("reading_mode") or "translation",
    })


def _update_note(c: Caller, a: dict) -> Any:
    body = {k: a[k] for k in ("note", "color", "quote") if a.get(k) is not None}
    return c.request("PATCH", f"/api/notes/{int(a['note_id'])}", body=body)


def _delete_note(c: Caller, a: dict) -> Any:
    return c.request("DELETE", f"/api/notes/{int(a['note_id'])}")


def _configure_folder_digest(c: Caller, a: dict) -> Any:
    body: dict[str, Any] = {"daily_digest_enabled": bool(a["enabled"])}
    if a.get("hour") is not None:
        body["daily_digest_hour"] = int(a["hour"])
    return c.request("PATCH", f"/api/folders/{int(a['folder_id'])}", body=body)


def _list_folder_digests(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/folder-digests", params={
        "folder_id": a.get("folder_id"),
        "folder": a.get("folder"),
        "limit": min(int(a.get("limit") or 10), 30),
    })
    if isinstance(out, list):
        return [{k: d.get(k) for k in ("id", "folder_id", "folder_name", "digest_date", "status", "headline",
                                       "summary", "entry_count", "generated_at", "error") if k in d} for d in out]
    return out


def _generate_folder_digest(c: Caller, a: dict) -> Any:
    body = {"digest_date": a["digest_date"]} if a.get("digest_date") else {}
    return c.request("POST", f"/api/folders/{int(a['folder_id'])}/digests/generate", body=body)


def _create_video_from_entry(c: Caller, a: dict) -> Any:
    return c.request("POST", "/api/createhub/tasks", body={"entry_id": int(a["entry_id"])})


def _create_video_from_report(c: Caller, a: dict) -> Any:
    return c.request("POST", "/api/createhub/tasks", body={"report_date": a["report_date"]})


def _retry_create_task(c: Caller, a: dict) -> Any:
    out = c.request("POST", f"/api/createhub/tasks/{int(a['task_id'])}/retry")
    return _slim_task(out) if isinstance(out, dict) and "id" in out else out


def _list_articles(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/articles", params={"limit": min(int(a.get("limit") or 20), 100)})
    if isinstance(out, dict) and isinstance(out.get("articles"), list):
        return {
            "mode": out.get("mode"),
            "platforms": out.get("platforms"),
            "articles": [{k: x.get(k) for k in ("id", "title", "status", "mode", "targets", "created_at") if k in x}
                         for x in out["articles"]],
        }
    return out


def _publish_article(c: Caller, a: dict) -> Any:
    body: dict[str, Any] = {
        "title": a.get("title") or "",
        "markdown": a["markdown"],
        "targets": a["targets"],
        "ai_generated": bool(a.get("ai_generated", True)),
    }
    if a.get("summary"):
        body["summary"] = a["summary"]
    if a.get("tags") is not None:
        body["tags"] = a["tags"]
    if a.get("mode"):
        body["mode"] = a["mode"]
    return c.request("POST", "/api/articles", body=body)


def _get_preferences(c: Caller, a: dict) -> Any:
    return c.request("GET", "/api/preferences")


def _update_preferences(c: Caller, a: dict) -> Any:
    return c.request("PATCH", "/api/preferences", body=a.get("values") or {})


def _list_channel_modules(c: Caller, a: dict) -> Any:
    return c.request("GET", "/api/channel-modules")


def _create_channel_module(c: Caller, a: dict) -> Any:
    return c.request("POST", "/api/channel-modules", body={"name": a["name"], "icon": a.get("icon") or "🧩"})


def _update_channel_module(c: Caller, a: dict) -> Any:
    body = {k: a[k] for k in ("name", "icon", "sort_order") if a.get(k) is not None}
    return c.request("PATCH", f"/api/channel-modules/{int(a['module_id'])}", body=body)


def _get_settings(c: Caller, a: dict) -> Any:
    out = c.request("GET", "/api/settings")
    if isinstance(out, list):
        q = (a.get("keyword") or "").strip().lower()
        rows = [
            {k: x.get(k) for k in ("key", "label", "group", "kind", "value", "help") if k in x}
            for x in out
            if not q or q in f"{x.get('key', '')} {x.get('label', '')} {x.get('group', '')}".lower()
        ]
        return {"total": len(rows), "fields": rows[:80]}
    return out


def _update_settings(c: Caller, a: dict) -> Any:
    return c.request("PUT", "/api/settings", body=a.get("values") or {})


# ---------------------------------------------------------------- 注册表
RW_CHANNELS = ("channels", "record", "full")
READ = ("read", "full")


def _ai_jobs_next(c: Caller, a: dict) -> Any:
    wait = max(0, min(int(a.get("wait") or 0), 20))
    data = c.request("GET", "/api/ai/jobs/next", params={"kinds": a.get("kinds") or "any", "wait": wait, "runner": "mcp"})
    return {"job": None} if data == {"ok": True} else data


def _ai_job_submit(c: Caller, a: dict) -> Any:
    job_id = int(a["job_id"])
    if a.get("error"):
        return c.request("POST", f"/api/ai/jobs/{job_id}/fail", body={"error": str(a["error"])})
    return c.request("POST", f"/api/ai/jobs/{job_id}/result", body={"output": a.get("output")})



def _plugin(c: Caller, plugin_id: str) -> dict | None:
    data = c.request("GET", "/api/plugins")
    for p in (data.get("plugins") if isinstance(data, dict) else None) or []:
        if p.get("id") == plugin_id:
            return p
    return None


def _list_plugins(c: Caller, a: dict) -> Any:
    data = c.request("GET", "/api/plugins")
    if not isinstance(data, dict) or "plugins" not in data:
        return data
    keep = ("id", "name", "description", "read_path", "actions", "usage")
    return {"plugins": [{k: p.get(k) for k in keep} for p in data["plugins"]]}


def _plugin_read(c: Caller, a: dict) -> Any:
    p = _plugin(c, str(a["plugin_id"]))
    if p is None:
        return {"error": "没有这个插件，或它没启用 / 没对外开放"}
    if not p.get("read_path"):
        return {"error": "这个插件没有可读的数据"}
    path, _, query = p["read_path"].partition("?")
    params = dict(pair.split("=", 1) for pair in query.split("&") if "=" in pair)
    return c.request("GET", path, params=params)


def _plugin_action(c: Caller, a: dict) -> Any:
    p = _plugin(c, str(a["plugin_id"]))
    if p is None:
        return {"error": "没有这个插件，或它没启用 / 没对外开放"}
    action = (p.get("actions") or {}).get(str(a["action"]))
    if not action:
        return {"error": f"插件没有动作 {a['action']}，可用：{', '.join(p.get('actions') or {}) or '无'}"}
    path = action["path"]
    for key, value in (a.get("params") or {}).items():
        path = path.replace("{" + str(key) + "}", str(value))
    if "{" in path:
        return {"error": f"路径参数没填全：{path}"}
    return c.request(action["method"], path, body=a.get("body"))


TOOLS: tuple[HubTool, ...] = (
    HubTool(
        "search_feed_catalog", "搜索订阅源目录",
        "在 InfoHub 内置的订阅源目录里找 RSS 源（八千多条：RSSHub 路由、中文独立博客、科技/AI 精选、工程博客等）。"
        "关键词空格分隔、每个词都要命中；中文英文都试试（例如「AI」「machine learning」「机器之心」）。"
        "返回的 id 交给 subscribe_from_catalog 订阅；type=rsshub 且 required_params 非空的，订阅时要给 params。",
        _obj({"query": {**S, "description": "关键词"}, "tag": {**S, "description": "按标签筛：精选、AI、科技、编程、中文、个人博客、论文……"},
              "lang": {**S, "enum": ["zh", "en"]}, "type": {**S, "enum": ["feed", "rsshub"]},
              "limit": {**I, "description": "返回条数，默认 12，最多 40"}}),
        ("read", "channels", "full"), _search_catalog, read_only=True,
    ),
    HubTool(
        "subscribe_from_catalog", "从目录订阅",
        "把目录里的一条订阅进 InfoHub，放进指定分组（分组不存在会自动新建）。已经订阅过会返回 409。",
        _obj({"entry_id": {**S, "description": "search_feed_catalog 返回的 id"},
              "folder": {**S, "description": "分组名"}, "title": {**S, "description": "自定义名称，可省略"},
              "params": {"type": "object", "additionalProperties": {"type": "string"},
                         "description": "RSSHub 路由参数，例如 {\"user\": \"DIYgod\"}"}}, ["entry_id"]),
        RW_CHANNELS, _subscribe_catalog,
    ),
    HubTool(
        "discover_feed", "从网址发现 RSS",
        "给一个网站地址，找出它的 RSS/Atom 地址。目录里搜不到的网站用这个。",
        _obj({"url": {**S, "description": "网站地址"}}, ["url"]), ("channels", "full"), _discover, read_only=True,
    ),
    HubTool(
        "add_feed", "添加订阅",
        "直接按地址添加一个渠道。kind 默认 rss；也可以是 twitter（X 用户名）、website（网页订阅）等。",
        _obj({"url": {**S, "description": "RSS 地址；kind=twitter 时是 X 用户名"},
              "kind": {**S, "enum": ["rss", "website", "twitter", "x_search", "hackernews", "github_trending", "reddit", "telegram", "v2ex"]},
              "folder": S, "title": S}, ["url"]),
        RW_CHANNELS, _add_feed,
    ),
    HubTool("list_folders", "列出分组", "列出所有分组（id、名称、图标、渠道数、是否开启每日日报）。", _obj({}),
            ("read", "channels", "record", "full"), _list_folders, read_only=True),
    HubTool("create_folder", "新建分组", "新建一个分组。icon 是一个 emoji，可省略；可同时开启每日日报。",
            _obj({"name": S, "icon": S, "daily_digest_enabled": B, "daily_digest_hour": I}, ["name"]), ("record", "full"), _create_folder),
    HubTool("update_folder", "修改分组", "改分组的名字、图标或每日 AI 日报开关（改名会带着里面的渠道一起改）。",
            _obj({"folder_id": I, "name": S, "icon": S, "daily_digest_enabled": B, "daily_digest_hour": I}, ["folder_id"]), ("record", "full"), _update_folder),
    HubTool("configure_folder_digest", "配置分组每日日报", "开启或关闭某个分组的 AI 每日日报，可选设置每天生成的小时（0-23，北京时间）。",
            _obj({"folder_id": I, "enabled": B, "hour": I}, ["folder_id", "enabled"]), ("record", "full"), _configure_folder_digest),
    HubTool("list_folder_digests", "列出分组日报", "列出某个分组或全部分组已生成的 AI 每日日报。",
            _obj({"folder_id": I, "folder": S, "limit": I}), READ, _list_folder_digests, read_only=True),
    HubTool("generate_folder_digest", "生成分组每日日报", "立即为指定分组生成今日（或指定日期 YYYY-MM-DD）的 AI 每日日报。",
            _obj({"folder_id": I, "digest_date": S}, ["folder_id"]), ("generate", "full"), _generate_folder_digest),
    # -- 笔记与划线高亮 -------------------------------------------------------
    HubTool("list_notes", "列出笔记", "列出用户的文章划线高亮与批注笔记（可按 entry_id、颜色、关键词筛选）。",
            _obj({"entry_id": I, "color": {**S, "enum": ["yellow", "green", "blue", "pink", "purple"]},
                  "search": S, "limit": I}), READ, _list_notes, read_only=True),
    HubTool("create_note", "创建文章笔记", "给指定文章添加一条高亮与批注笔记（color 默认 yellow）。",
            _obj({"entry_id": I, "quote": {**S, "description": "摘录或高亮的原文片段"},
                  "note": {**S, "description": "自己的想法或批注"},
                  "color": {**S, "enum": ["yellow", "green", "blue", "pink", "purple"]},
                  "reading_mode": {**S, "enum": ["translation", "original", "both", "ai"]}}, ["entry_id", "quote"]),
            ("reader_write", "record", "full"), _create_note),
    HubTool("update_note", "修改笔记", "修改一条已有笔记的批注内容或高亮颜色。",
            _obj({"note_id": I, "note": S, "color": {**S, "enum": ["yellow", "green", "blue", "pink", "purple"]}, "quote": S}, ["note_id"]),
            ("reader_write", "record", "full"), _update_note),
    HubTool("delete_note", "删除笔记", "删除一条笔记。不可撤销，必须先得到用户明确同意。",
            _obj({"note_id": I}, ["note_id"]), ("reader_write", "record", "full"), _delete_note, destructive=True),
    HubTool(
        "list_feeds", "列出订阅",
        "列出已添加的渠道。folder 传空字符串表示「未分组」；only_errors=true 只看抓取报错的。",
        _obj({"kind": S, "folder": {**S, "description": "分组名；空字符串=未分组"}, "query": S,
              "only_errors": B, "limit": I}),
        ("read", "channels", "full"), _list_feeds, read_only=True,
    ),
    HubTool(
        "update_feed", "修改订阅", "改一个渠道的名称、分组、启停、AI 页面或痛点扫描开关。folder 传空字符串=移出分组。",
        _obj({"feed_id": I, "title": S, "folder": S, "is_active": B, "ai_page_enabled": B, "pain_scan": B, "icon": S}, ["feed_id"]),
        RW_CHANNELS, _update_feed,
    ),
    HubTool(
        "move_feeds", "批量移动分组", "把多个渠道一次移到同一个分组（不存在会新建；空字符串=未分组）。AI 自动分组用它。",
        _obj({"feed_ids": {"type": "array", "items": I}, "folder": S}, ["feed_ids", "folder"]),
        RW_CHANNELS, _move_feeds,
    ),
    HubTool("delete_feed", "删除订阅", "删除一个渠道和它抓到的内容。不可撤销：必须先得到用户明确同意。",
            _obj({"feed_id": I}, ["feed_id"]), ("full",), _delete_feed, destructive=True),
    HubTool(
        "list_entries", "列出文章", "按渠道、分组、关键词列出最近的文章（最新在前）。",
        _obj({"feed_id": I, "folder": S, "search": S, "unread_only": B, "starred_only": B, "limit": I}),
        READ, _list_entries, read_only=True,
    ),
    HubTool("get_entry", "读一篇文章", "取一篇文章的正文（纯文本，默认最多 6000 字）。",
            _obj({"entry_id": I, "max_chars": I}, ["entry_id"]), READ, _get_entry, read_only=True),
    HubTool("summarize_entry", "AI 摘要", "用设置里的摘要模型给文章生成摘要并保存。",
            _obj({"entry_id": I}, ["entry_id"]), ("reader_write", "full"), _entry_action("summarize")),
    HubTool("translate_entry", "翻译文章", "把文章翻译成中文并保存。",
            _obj({"entry_id": I}, ["entry_id"]), ("reader_write", "full"), _entry_action("translate")),
    HubTool("fetch_entry_content", "抓取全文", "重新抓取文章原网页的正文（RSS 只给了摘要时用）。",
            _obj({"entry_id": I}, ["entry_id"]), ("reader_write", "full"), _entry_action("fetch-content")),
    HubTool("mark_entries", "标记文章", "批量把文章标成已读/未读、加星/取消加星。",
            _obj({"entry_ids": {"type": "array", "items": I}, "is_read": B, "is_starred": B}, ["entry_ids"]),
            ("reader_write", "full"), _mark_entries),
    # -- 信息渠道模块与界面/系统设置 -------------------------------------------
    HubTool("list_channel_modules", "列出信息渠道模块", "列出用户自建的信息渠道模块（id、名称、图标、网站数）。",
            _obj({}), ("read", "channels", "reader_write", "full"), _list_channel_modules, read_only=True),
    HubTool("create_channel_module", "新建信息渠道模块", "新建一个信息渠道模块（如「审美网站」「行业博客」）。",
            _obj({"name": S, "icon": S}, ["name"]), ("channels", "reader_write", "full"), _create_channel_module),
    HubTool("update_channel_module", "修改信息渠道模块", "修改信息渠道模块的名称、图标或排序。",
            _obj({"module_id": I, "name": S, "icon": S, "sort_order": I}, ["module_id"]),
            ("channels", "reader_write", "full"), _update_channel_module),
    HubTool("get_preferences", "读取个人偏好设置", "读取当前用户的界面偏好与阅读习惯设置。",
            _obj({}), ("settings", "read_all", "full"), _get_preferences, read_only=True),
    HubTool("update_preferences", "修改个人偏好设置", "局部更新当前用户的个人偏好（传键值对字典 values）。",
            _obj({"values": {"type": "object", "description": "要修改的偏好键值对"}}, ["values"]),
            ("settings", "full"), _update_preferences),
    HubTool("get_settings", "读取系统运行设置", "读取 InfoHub 全站运行设置（管理员专用，可按 keyword 过滤）。",
            _obj({"keyword": S}), ("settings", "read_all", "full"), _get_settings, read_only=True, level="admin"),
    HubTool("update_settings", "修改系统运行设置", "修改 InfoHub 全站运行设置（管理员专用，传键值对字典 values）。",
            _obj({"values": {"type": "object", "description": "要修改的设置项键值对"}}, ["values"]),
            ("settings", "full"), _update_settings, level="admin"),
    HubTool("list_reports", "列出日报", "最近的日报（日期、状态、标题）。", _obj({"limit": I}), READ, _list_reports,
            read_only=True, level="admin"),
    HubTool("get_report", "读日报", "取某一天的日报全文。day 形如 2026-12-03。",
            _obj({"day": S}, ["day"]), READ, _get_report, read_only=True, level="admin"),
    # -- 创作者：成片任务、稿件台、发布 -----------------------------------------
    HubTool("list_create_tasks", "列出成片任务", "最近的视频任务（状态、标题、失败原因）。只看得到自己的。",
            _obj({"limit": I}), ("generate", "full"), _list_create_tasks, read_only=True, level="creator"),
    HubTool("get_create_task", "看成片任务", "一条视频任务的详情。",
            _obj({"task_id": I}, ["task_id"]), ("generate", "full"), _get_create_task, read_only=True, level="creator"),
    HubTool("create_video_from_entry", "文章做成视频", "把指定文章排进 CreateHub 视频制作队列。",
            _obj({"entry_id": I}, ["entry_id"]), ("generate", "full"), _create_video_from_entry, level="admin"),
    HubTool("create_video_from_report", "日报做成视频", "把指定日期（YYYY-MM-DD）的日报排进 CreateHub 视频制作队列。",
            _obj({"report_date": S}, ["report_date"]), ("generate", "full"), _create_video_from_report, level="admin"),
    HubTool("retry_create_task", "重试视频任务", "重试一条失败的视频制作任务。",
            _obj({"task_id": I}, ["task_id"]), ("generate", "full"), _retry_create_task, level="creator"),
    HubTool("list_articles", "列出图文发布", "列出图文发布记录和支持的图文平台（如知乎、CSDN）。",
            _obj({"limit": I}), ("publish_read", "full"), _list_articles, read_only=True, level="admin"),
    HubTool("publish_article", "发布图文稿件",
            "把一篇 Markdown 文章提交到知乎/CSDN 等平台发布或存草稿。targets 如 [{\"platform\":\"zhihu\"}]。"
            "发布不可撤销：提交前必须先得到用户明确同意。",
            _obj({"title": S, "markdown": S, "summary": S, "tags": {"type": "array", "items": S},
                  "targets": {"type": "array", "items": {"type": "object", "properties": {"platform": S, "account": S}, "required": ["platform"]}},
                  "mode": {**S, "enum": ["draft", "publish"]}, "ai_generated": B}, ["markdown", "targets"]),
            ("publish", "full"), _publish_article, destructive=True, level="admin"),
    HubTool("list_desk", "列出稿件台", "稿件台里的成片：view = making（出片中）/ review（待确认）/ approved（已通过）/ published / rejected。",
            _obj({"view": S, "limit": I}), ("generate", "publish_read", "full"), _list_desk, read_only=True, level="creator"),
    HubTool("approve_and_publish", "通过并发布",
            "把稿件台里一条成片标为通过，并排进发布队列。targets 是 {平台: 账号key}，不给就用稿件上已有的目标。"
            "发布不可撤销：必须先得到用户明确同意。",
            _obj({"task_id": I, "targets": {"type": "object", "additionalProperties": S}, "publish": B}, ["task_id"]),
            ("publish", "full"), _approve_desk, destructive=True, level="creator"),
    HubTool("list_publish_accounts", "列出发布账号", "自己绑定的各平台发布账号（平台、账号 key、是否登录着）。",
            _obj({}), ("publish_read", "full"), _list_accounts, read_only=True, level="creator"),
    HubTool("list_publish_log", "发布记录", "最近的发布记录（发到哪、成没成功、链接）。",
            _obj({"limit": I}), ("publish_read", "full"), _list_publish_log, read_only=True, level="creator"),
    # -- 外部 Agent（2026-12-06）：Claude Code / Codex 会话可以直接接本账号的 AI 任务。网页 AI 助手里不出现。
    HubTool("ai_jobs_next", "领一个 AI 任务",
            "领取一个等着外部 Agent 完成的 InfoHub AI 任务（摘要、日报、分镜……）。返回 instructions、prompt 和可选的 "
            "output_schema：按 instructions 回答 prompt，有 output_schema 时只回一个符合它的 JSON。完成后用 ai_job_submit 交回。"
            "没有任务时返回 {\"job\": null}。",
            _obj({"kinds": {**S, "description": "我能跑的执行器类型，逗号分隔：codex,claude,any"},
                  "wait": {**I, "description": "没任务时最多等几秒（0-20）"}}),
            ("ai_worker", "full"), _ai_jobs_next, extra={"mcp_only": True}),
    HubTool("ai_job_submit", "交回 AI 任务",
            "交回 ai_jobs_next 领到的任务结果。成功给 output（文本或 JSON 对象）；做不了就给 error 说明原因。",
            _obj({"job_id": I, "output": {"description": "答案：文本，或符合 output_schema 的 JSON"}, "error": S}, ["job_id"]),
            ("ai_worker", "full"), _ai_job_submit, extra={"mcp_only": True}),
    # -- 插件（2026-12-06）：对外开放的信息工具（需求雷达、日报、自动化、数据插件……）。
    HubTool("list_plugins", "列出插件",
            "列出这个凭据能用的 InfoHub 插件（需求雷达、日报、自动化、管理员建的数据插件等）：id、说明、可读数据、可执行动作。",
            _obj({}), ("plugins", "read", "read_all", "full"), _list_plugins, read_only=True),
    HubTool("plugin_read", "读插件数据", "读一个插件对外提供的数据（先用 list_plugins 看 id）。",
            _obj({"plugin_id": S}, ["plugin_id"]), ("plugins", "read", "read_all", "full"), _plugin_read, read_only=True),
    HubTool("plugin_action", "执行插件动作",
            "执行插件的一个动作（list_plugins 里的 actions）。params 填路径里的 {参数}，body 是请求体。会改动数据，先征得用户同意。",
            _obj({"plugin_id": S, "action": S, "params": {"type": "object"}, "body": {"description": "JSON 请求体"}},
                 ["plugin_id", "action"]), ("plugins", "full"), _plugin_action),
    HubTool(
        "list_api_endpoints", "列出全部接口",
        "列出 InfoHub 当前凭据能调用的全部 HTTP 接口（方法、路径、说明），可按关键词筛。专门工具没覆盖的功能先用它找接口，再用 call_api 调。",
        _obj({"keyword": {**S, "description": "按路径/说明/分类筛，例如 feeds、report、publish"}}),
        tuple(api_tokens.SCOPES), _list_endpoints, read_only=True,
    ),
    HubTool(
        "call_api", "调用任意接口",
        "直接调用 InfoHub 的任意 HTTP 接口（路径以 /api/ 开头，路径参数直接写进路径）。GET 的参数放 query，其余放 body。"
        "删除和发布这类不可撤销的操作必须先得到用户明确同意。",
        _obj({"method": {**S, "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]}, "path": S,
              "query": {"type": "object"}, "body": {"description": "JSON 请求体"}}, ["method", "path"]),
        tuple(api_tokens.SCOPES), _call_api, destructive=True,
    ),
)
BY_NAME = {t.name: t for t in TOOLS}


LEVELS = ("user", "creator", "admin")


def level_of(principal) -> str:
    """Principal → 能看到哪一层的工具。没有 principal 按最低一层算（不再默认全部）。"""
    if principal is None:
        return "user"
    if getattr(principal, "is_admin", False):
        return "admin"
    return "creator" if getattr(principal, "creator", False) else "user"


def _scope_allows_tool(t: HubTool, scopes: frozenset[str] | None) -> bool:
    if scopes is None:
        return True
    if "read_all" in scopes and (t.read_only or t.name == "call_api"):
        return True
    if "write_safe" in scopes and (not t.destructive or t.name == "call_api"):
        return True
    return bool(set(t.scopes) & scopes)


def visible(scopes: frozenset[str] | None, level: str = "user") -> list[HubTool]:
    """这个凭据在工具列表里能看到哪些：令牌的权限（网页会话 scopes=None 不限）× 用户的能力层级。"""
    rank = LEVELS.index(level) if level in LEVELS else 0
    return [
        t for t in TOOLS
        if LEVELS.index(t.level) <= rank and _scope_allows_tool(t, scopes)
    ]


def run(caller: Caller, name: str, args: dict | None) -> Any:
    tool = BY_NAME.get(name)
    if tool is None:
        return {"error": f"没有这个工具：{name}"}
    try:
        return tool.run(caller, dict(args or {}))
    except (KeyError, TypeError, ValueError) as exc:
        return {"error": f"参数不对：{type(exc).__name__}: {exc}"}
