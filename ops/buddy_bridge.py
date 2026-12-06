#!/usr/bin/env python3
"""Maintain a private InfoHub -> Buddy SSH bridge; no public InfoHub listener."""
import json
import os
import re
import signal
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ID = "infohub-buddy-bridge"
HOME = Path.home()
HUB = Path(os.environ.get("INFOHUB_SCRIPT_HUB", str(HOME / ".local/share/script-hub")))

def config():
    values = {}
    path = HUB / "config" / (ID + ".env")
    if path.is_file():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key in {"BUDDY_SSH_HOST", "BUDDY_SSH_USER", "BUDDY_REMOTE_PORT", "INFOHUB_LOCAL_PORT"}:
                values[key] = value.strip().strip('"')
    values.update({k: os.environ[k] for k in values if k in os.environ})
    host = values.get("BUDDY_SSH_HOST", "")
    user = values.get("BUDDY_SSH_USER", "admin")
    if not host:
        raise ValueError("BUDDY_SSH_HOST is missing (set it in " + str(path) + ")")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", host) or not re.fullmatch(r"[a-z_][a-z0-9_-]*", user):
        raise ValueError("Invalid SSH target")
    remote, local = int(values.get("BUDDY_REMOTE_PORT", "18100")), int(values.get("INFOHUB_LOCAL_PORT", "8100"))
    if not (1024 <= remote <= 65535 and 1024 <= local <= 65535):
        raise ValueError("Invalid bridge port")
    return host, user, remote, local

def record(status, duration, note):
    directory = HUB / "runs"; directory.mkdir(parents=True, exist_ok=True)
    row = {"at": datetime.now(timezone.utc).isoformat(), "status": status, "ok": int(status == "ok"),
           "failed": int(status == "fail"), "durationSec": round(duration, 2), "note": note}
    with (directory / (ID + ".jsonl")).open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")

def registry():
    directory = HUB / "registry"; directory.mkdir(parents=True, exist_ok=True)
    spec = {"id": ID, "name": "Buddy 发布连接", "purpose": "通过专用 SSH 隧道把 InfoHub 发布 API 接到 Buddy；仅监听杭州服务器回环地址",
            "owner": "infohub", "unit": ID + ".service", "schedule": "常驻服务；断线自动重连（北京时间）",
            "logPath": "journalctl --user -u " + ID + ".service",
            "config": {"applyHint": "重启 infohub-buddy-bridge.service 后生效；密钥在 ~/.config/infohub，不进入配置面板",
                       "fields": [{"key": "BUDDY_SSH_HOST", "label": "杭州 SSH 地址", "type": "text", "default": ""},
                                  {"key": "BUDDY_SSH_USER", "label": "SSH 用户", "type": "text", "default": "admin"},
                                  {"key": "BUDDY_REMOTE_PORT", "label": "杭州回环端口", "type": "number", "min": 1024, "max": 65535, "default": 18100},
                                  {"key": "INFOHUB_LOCAL_PORT", "label": "InfoHub 本机端口", "type": "number", "min": 1024, "max": 65535, "default": 8100}]}}
    path = directory / (ID + ".json"); temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(spec, ensure_ascii=False, indent=2));temp.replace(path)

def main():
    started = time.monotonic(); child = None; stopping = False
    def stop(signum, frame):
        nonlocal stopping
        stopping = True
        if child is not None: child.terminate()
    signal.signal(signal.SIGTERM, stop);signal.signal(signal.SIGINT, stop)
    try:
        registry(); host,user,remote,local=config()
        key = HOME / ".config/infohub/buddy-bridge_ed25519"
        known = HOME / ".config/infohub/buddy-bridge_known_hosts"
        if not key.is_file() or not known.is_file():
            raise RuntimeError("Bridge key or verified known_hosts is missing")
        args = ["ssh", "-N", "-T", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile="+str(known),
                "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3", "-i", str(key),
                "-R", f"127.0.0.1:{remote}:127.0.0.1:{local}", user+"@"+host]
        child = subprocess.Popen(args)
        code = child.wait()
        record("ok" if stopping else "fail", time.monotonic()-started, "连接已停止" if stopping else f"SSH 连接结束（exit={code}），等待重连")
        return 0 if stopping else 1
    except Exception as exc:
        record("fail", time.monotonic()-started, str(exc)[:500]);return 1

if __name__ == "__main__":
    raise SystemExit(main())
