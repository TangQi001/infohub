"""「开始使用」清单（2026-12-05，开源版）：新装的站点要配哪几样、配好了没有。只给管理员。

每项：id、标题、状态（ok 已就绪 / todo 还没配 / warn 建议处理 / info 提示）、一句说明，
target 告诉前端点「去设置」跳到设置中心哪个模块哪一页。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import AIProvider, Feed, User
from ..services import heartbeat, runtime_settings

router = APIRouter(prefix="/setup", tags=["setup"])

PUBLIC_RSSHUB = "https://rsshub.rssforever.com"
SIGNUP_LABEL = {"open": "开放注册", "invite": "邀请制", "closed": "关闭注册"}


def _item(id: str, label: str, status: str, detail: str, module: str | None = None, tab: str | None = None) -> dict:
    return {"id": id, "label": label, "status": status, "detail": detail,
            "target": {"module": module, "tab": tab} if module else None}


def _fresh(name: str, within: int) -> tuple[bool, dict | None]:
    beat = heartbeat.read(name)
    return bool(beat and beat.get("age", 1e9) <= within), beat


@router.get("/status", summary="新站点配置清单")
def status(db: Session = Depends(get_db)) -> dict:
    conf = runtime_settings.load(db)
    items: list[dict] = []

    initial = settings.data_dir / "initial-admin-password.txt"
    items.append(_item(
        "admin", "管理员密码",
        "warn" if initial.exists() else "ok",
        f"还留着自动生成的初始密码文件（{initial.name}）。登录后在右上角头像 → 我的账号改密码，再把这个文件删掉。"
        if initial.exists() else "管理员密码已经设置好。",
    ))

    providers = db.scalar(select(func.count()).select_from(AIProvider).where(AIProvider.enabled.is_(True))) or 0
    model = str(conf.get("ai_model") or "")
    if not providers:
        items.append(_item("ai", "AI 供应商", "todo",
                           "摘要、AI 页面、日报和 AI 助手都要用。填一家 OpenAI 兼容的接口（地址 + Key）。没有也能当普通阅读器用。",
                           "providers", "aiproviders"))
    elif not model:
        items.append(_item("ai", "AI 供应商", "todo", f"已登记 {providers} 家供应商，还没选默认模型。", "process", "ai"))
    else:
        items.append(_item("ai", "AI 供应商", "ok", f"{providers} 家供应商，默认模型 {model}。", "providers", "aiproviders"))

    provider = str(conf.get("translate_provider") or "")
    items.append(_item("translation", "翻译", "ok" if provider else "todo",
                       f"当前用 {provider} 翻译外文标题和正文。" if provider else "还没选翻译方式。",
                       "process", "translation"))

    rsshub = str(conf.get("rsshub_base_url") or "").rstrip("/")
    items.append(_item(
        "rsshub", "RSSHub 实例",
        "info" if not rsshub or rsshub == PUBLIC_RSSHUB else "ok",
        "订阅源目录里 4000 多个 RSSHub 路由默认走公共实例，可能限流或失效；人多的话建议自建一个再填进来。"
        if not rsshub or rsshub == PUBLIC_RSSHUB else f"用的是 {rsshub}。",
        "collect", "collection",
    ))

    mode = str(conf.get("signup_mode") or "closed")
    users = db.scalar(select(func.count()).select_from(User)) or 0
    items.append(_item("signup", "注册方式", "info",
                       f"{SIGNUP_LABEL.get(mode, mode)}，现有 {users} 个账号。要对外开放就改成开放或邀请制。",
                       "users", "signup"))

    ok, beat = _fresh("worker", 180)
    items.append(_item("worker", "后台采集", "ok" if ok else "warn",
                       "worker 在跑，订阅源会按时抓取。" if ok else
                       ("worker 很久没心跳了，订阅源不会更新。看看 worker 容器的日志。" if beat else
                        "还没收到 worker 心跳。刚启动的话等一分钟；一直没有就看 worker 容器。")))

    ok, beat = _fresh("browser", 180)
    items.append(_item("browser", "浏览器服务（可选）", "ok" if ok else "info",
                       "在跑：可以扫码登录 X、抖音、小红书等账号，自动发布也靠它。" if ok else
                       "没开。扫码登录社交账号和自动发布需要它：docker compose --profile browser up -d。",
                       "connections", "connections"))

    feeds = db.scalar(select(func.count()).select_from(Feed)) or 0
    items.append(_item("feeds", "订阅源", "ok" if feeds else "todo",
                       f"全站共 {feeds} 个订阅源。" if feeds else "还没有订阅源。点侧栏「添加订阅」，或从订阅源目录里挑。",
                       "rss", "feeds"))

    if not settings.cookie_secure:
        items.append(_item("https", "HTTPS", "info",
                           "登录 cookie 没开 Secure。对外用 https 访问时，在 .env 里设 INFOHUB_COOKIE_SECURE=true。"))

    done = sum(1 for i in items if i["status"] == "ok")
    return {"items": items, "done": done, "total": len(items),
            "todo": sum(1 for i in items if i["status"] == "todo")}
