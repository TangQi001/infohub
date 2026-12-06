#!/usr/bin/env python3
"""Publish a local systemd timer inventory and execute narrowly scoped switches."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError

from ops_runner import STORE, api

STATUS = STORE / "createhub" / "_status" / "local-automations.json"
TIMER_DIR = Path.home() / ".config/systemd/user"
RETIRED = {"demand-radar.timer", "infohub-create.timer", "infohub-demand-radar.timer"}
# 定时器在网页上显示的名字。自己的定时器写进 ~/.config/infohub/automations.json：
#   {"names": {"my-backup.timer": "资料备份"}, "system_timers": ["launchpadlib-cache-clean.timer"]}
# system_timers：装在 /usr/lib/systemd/user 下、但在这个用户的 systemd 里跑的定时器，也列出来。
CONFIG = Path(os.environ.get("INFOHUB_AUTOMATIONS_CONFIG", str(Path.home() / ".config/infohub/automations.json")))
NAMES = {"infohub-system-status.timer": "系统状态采集"}


def _config() -> dict:
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def inventory() -> dict[str, dict]:
    custom = {
        file.name for file in TIMER_DIR.glob("*.timer")
        if file.is_file() and file.name not in RETIRED and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.timer", file.name)
    }
    conf = _config()
    names = {**NAMES, **{str(k): str(v) for k, v in (conf.get("names") or {}).items()}}
    for unit in conf.get("system_timers") or []:
        if re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.timer", str(unit)) and Path("/usr/lib/systemd/user", str(unit)).is_file():
            custom.add(str(unit))
    units = sorted(custom)
    if not units:
        return {}
    output = subprocess.run(
        ["systemctl", "--user", "show", "--property", "Id,Description,LoadState,ActiveState,UnitFileState", *units],
        check=True, capture_output=True, text=True, timeout=10,
    ).stdout
    rows = {}
    for block in output.strip().split("\n\n"):
        properties = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        unit = properties.get("Id", "")
        if unit not in units or properties.get("LoadState") != "loaded":
            continue
        desc = properties.get("Description") or unit
        file_state = properties.get("UnitFileState", "")
        on_boot = file_state == "enabled"
        active = properties.get("ActiveState") == "active"
        rows[unit] = {
            "id": unit, "name": names.get(unit, desc), "kind": "timer", "description": desc,
            "enabled": active or on_boot, "active": active, "enabled_at_boot": on_boot,
            "controllable": file_state in ("enabled", "enabled-runtime", "disabled"),
        }
    return rows


def write_snapshot(items: dict[str, dict]) -> None:
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    data = {"updated_at": datetime.now(timezone.utc).isoformat(), "items": list(items.values())}
    fd, path = tempfile.mkstemp(prefix=".local-automations.", dir=STATUS.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(data, output, ensure_ascii=False)
        os.chmod(path, 0o644)
        os.replace(path, STATUS)
    finally:
        Path(path).unlink(missing_ok=True)


def process(job: dict) -> None:
    unit, enabled = job.get("unit"), job.get("on")
    systems = inventory()
    ok = False
    message = "此任务当前无法通过自动化页面开关"
    if unit in systems and systems[unit]["controllable"] and isinstance(enabled, bool):
        try:
            result = subprocess.run(
                ["systemctl", "--user", "enable" if enabled else "disable", "--now", unit],
                capture_output=True, text=True, timeout=25,
            )
            systems = inventory()
            state = systems.get(unit, {})
            ok = result.returncode == 0 and state.get("enabled_at_boot") == enabled and state.get("active") == enabled
            message = "已开启" if ok and enabled else "已暂停" if ok else (result.stderr.strip()[-350:] or "开关状态未生效")
        except (OSError, subprocess.SubprocessError):
            message = "本机开关执行失败或超时"
    write_snapshot(systems)
    api(f"/automations/host/{job['id']}/result", method="POST", body={
        "ok": ok, "result": message, "started_at": job["started_at"],
    })


def main() -> None:
    next_refresh = 0.0
    while True:
        try:
            if time.monotonic() >= next_refresh:
                write_snapshot(inventory())
                next_refresh = time.monotonic() + 20
            job = api("/automations/host/claim", method="POST", timeout=8).get("job")
            if job:
                process(job)
        except (URLError, OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"本机自动化助手：{exc}", flush=True)
        time.sleep(3)


if __name__ == "__main__":
    main()
