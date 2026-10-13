"""Container-native system overview. No Docker socket or host systemd is needed."""
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from ..config import settings
from ..db import session_scope
from ..run_history import record
from . import heartbeat, runtime_settings, module_health

REGISTRY = Path(__file__).resolve().parent.parent / "modules/system.json"
OUT = Path(settings.data_dir) / "_status/system.json"

def write_snapshot():
    started = time.monotonic()
    try:
        registry = json.loads(REGISTRY.read_text())
        modules = []
        with session_scope() as db:
            conf = runtime_settings.load(db, fresh=True)
            for module in registry["modules"]:
                item = dict(module)
                state, message = module_health._status(db, registry["aliases"][module["id"]], conf)
                item["status"] = {"state": "error" if state == "down" else state, "text": message}
                if module["id"] == "create-runner":
                    paused = (Path(settings.data_dir) / "createhub/_status/create.paused").exists()
                    item["timers"] = [{"unit": "infohub-create.timer", "active": not paused, "enabled": not paused}]
                    if paused:
                        item["status"] = {"state": "off", "text": "出片已暂停"}
                modules.append(item)
        snapshot = {k: registry.get(k) for k in ("lines", "edges", "map")}
        snapshot.update(generated_at=datetime.now(timezone.utc).isoformat(),
                        host={"name": "InfoHub containers"}, modules=modules)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        tmp = OUT.with_suffix(".tmp")
        tmp.write_text(json.dumps(snapshot, ensure_ascii=False))
        tmp.replace(OUT)
        record("infohub-system-status", "InfoHub 系统总览", "根据数据库和心跳更新模块状态",
               ok=1, failed=0, duration=time.monotonic()-started, note="状态快照已更新")
    except Exception:
        record("infohub-system-status", "InfoHub 系统总览", "根据数据库和心跳更新模块状态",
               ok=0, failed=1, duration=time.monotonic()-started, note="状态快照更新失败，请查看 worker 日志")
        raise
