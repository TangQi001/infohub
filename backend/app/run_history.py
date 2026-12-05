"""Shared run history for the script hub. No credentials belong in these files."""
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

def root():
    """运行记录写到哪；没配 INFOHUB_SCRIPT_HUB 就不记（返回 None）。"""
    value = os.environ.get("INFOHUB_SCRIPT_HUB", "").strip()
    # oss:private-begin
    value = value or str(Path.home() / ".local/share/script-hub")
    # oss:private-end
    return Path(value) if value else None

def runtime_env(script_id):
    if root() is None:
        return {}
    path = root() / "config" / (script_id + ".env")
    out = {}
    try:
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key in {"INFOHUB_CREATE_DAILY_LIMIT"}:
                raw = value.strip().strip('"')
                if raw.isdigit():
                    out[key] = raw
    except OSError:
        pass
    return out

def record(script_id, name, purpose, *, ok, failed, duration, note="", log_path=""):
    base = root()
    if base is None:
        return
    registry = base / "registry"; runs = base / "runs"
    registry.mkdir(parents=True, exist_ok=True); runs.mkdir(parents=True, exist_ok=True)
    spec = {"id": script_id, "name": name, "purpose": purpose, "owner": "infohub",
            "schedule": "InfoHub 容器队列 / 定期运行（北京时间）",
            "logPath": log_path}
    if script_id == "infohub-create":
        spec["config"] = {"applyHint": "下一批领活时生效",
                          "fields": [{"key": "INFOHUB_CREATE_DAILY_LIMIT", "label": "每天日报视频上限",
                                      "type": "number", "min": 0, "max": 20, "default": 4}]}
    fd, tmp = tempfile.mkstemp(dir=registry, prefix="." + script_id + "-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(spec, f, ensure_ascii=False)
        os.chmod(tmp, 0o644)
        os.replace(tmp, registry / (script_id + ".json"))
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    status = "partial" if ok and failed else "fail" if failed else "ok"
    line = {"at": datetime.now(timezone.utc).isoformat(), "status": status, "ok": ok,
            "failed": failed, "durationSec": round(duration, 2), "note": str(note)[:500]}
    fd = os.open(runs / (script_id + ".jsonl"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    with os.fdopen(fd, "a") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
