"""ops_requests 队列：网页上要「别处」去做的事排在这里，谁能做谁来领（2026-10-10 拆开）。

两个领活的：
- **宿主机工作台助手**（ops/ops_runner.py）：beatreel 相关、开关 systemd 定时器——只有宿主机做得了。
- **浏览器会话模块**（app/modules/browser/worker.py，browser 容器）：平台扫码登录、查登录、发图文——要开浏览器、要用登录态。

各领各的（BROWSER_ACTIONS 只给浏览器模块），不会抢错。领了 30 分钟还没回话的当它死了，放回队列。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import OpsRequest

DEMAND_RADAR = "demand_radar"
AUTOMATION_SWITCH = "automation_switch"
DEDICATED_HOST_ACTIONS = frozenset({DEMAND_RADAR, AUTOMATION_SWITCH})
BROWSER_ACTIONS = frozenset({
    "account_check", "account_login", "account_login_input", "account_login_cancel", "article_publish",
    "publish_now",
})
STALE = timedelta(minutes=30)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def claim(db: Session, *, only: frozenset[str] | None = None, skip: frozenset[str] | None = None) -> OpsRequest | None:
    """领一条（改成 running）。调用方提交。only / skip 二选一限定动作。"""
    now = _now()
    stmt = select(OpsRequest).where(
        (OpsRequest.status == "pending")
        | ((OpsRequest.status == "running") & (OpsRequest.started_at < now - STALE))
    )
    if only is not None:
        stmt = stmt.where(OpsRequest.action.in_(sorted(only)))
    if skip:
        stmt = stmt.where(OpsRequest.action.not_in(sorted(skip)))
    r = db.execute(stmt.order_by(OpsRequest.id).limit(1).with_for_update(skip_locked=True)).scalar_one_or_none()
    if r is None:
        return None
    r.status = "running"
    r.started_at = now
    return r


def finish(db: Session, r: OpsRequest, ok: bool, result: str) -> None:
    r.status = "done" if ok else "failed"
    r.result = (result or "")[:8000]
    r.finished_at = _now()


def payload(r: OpsRequest) -> dict:
    try:
        return json.loads(r.payload) if r.payload else {}
    except ValueError:
        return {}
