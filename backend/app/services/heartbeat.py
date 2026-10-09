"""常驻进程的心跳（2026-10-10）：模块页靠它判断「这个进程还活着没」。

每个进程隔一会儿往 <data_dir>/_status/heartbeat/<名字>.json 写一下时间；api、worker、browser 三个容器
挂的是同一个 /data，宿主机上的两个助手（ops_runner、create_runner）不挂，由 api 在它们来领活时代写。
写文件而不是写数据库：心跳一分钟好几次，不值得占一条连接、也不该进备份。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import settings

logger = logging.getLogger(__name__)

_last: dict[str, float] = {}


def _dir() -> Path:
    return Path(settings.data_dir) / "_status" / "heartbeat"


def beat(name: str, *, every: float = 20.0, **info: Any) -> None:
    """记一次心跳。同一个进程里 every 秒内重复调用只写一次。写不了不报错（心跳不能把正事弄挂）。"""
    now = time.monotonic()
    if now - _last.get(name, -1e9) < every:
        return
    _last[name] = now
    try:
        d = _dir()
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f".{name}.tmp"
        tmp.write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(), **info}, ensure_ascii=False))
        tmp.replace(d / f"{name}.json")
    except OSError as exc:
        logger.debug("heartbeat %s not written: %s", name, exc)


def read(name: str) -> dict | None:
    """{"at": ISO 时间, "age": 距今秒数, ...写的时候带的信息}；从没写过返回 None。"""
    p = _dir() / f"{name}.json"
    try:
        data = json.loads(p.read_text())
        at = datetime.fromisoformat(data["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    data["age"] = max(0, int((datetime.now(timezone.utc) - at).total_seconds()))
    return data
