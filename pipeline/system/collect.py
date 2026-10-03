#!/usr/bin/env python3
"""系统总览的宿主机采集器。

按 modules.json 探测每个模块现在怎么样，写成 system.json，给 InfoHub 的「系统总览」页读。
每分钟跑一次（deploy/infohub-system-status.timer）。

**只读**：不启停任何服务、不改任何文件。唯一的写操作是输出那一个 JSON——先写临时文件
再改名，读的一方永远看不到半个文件。

为什么在宿主机上采、而不是让 InfoHub 容器自己查：容器看不见宿主机的 systemd 和 docker；
而把 docker.sock 挂进一个对局域网开放的 web 容器，等于把整台机器交出去。

只用标准库：和 create_runner.py 一样由系统 python3 直接跑，不依赖任何 venv。

加一个模块只改 modules.json；只有出现一种新的「怎么判断它活着」才需要改这里（PROBES）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path.home()
HERE = Path(__file__).resolve().parent
REGISTRY = HERE / "modules.json"
OUT = Path(
    os.environ.get(
        "SYSTEM_STATUS_OUT",
        str(HOME / "Project/Store/infohub/createhub/_status/system.json"),
    )
)
TUOKEN = HOME / "tuoken"
MANIFEST = TUOKEN / "content" / "distribute-manifest.json"
HEAVY_LOCK = TUOKEN / "logs" / ".heavy.lock"
# 2026-10-03 起内容工厂在资产目录里，不在同步树里了。
FACTORY = Path(os.environ.get("CF_FACTORY", str(HOME / "Project/Store/infohub/factory")))
FACTORY_STAGES = ("1-稿件", "2-出片中", "3-待确认", "4-待发布", "5-已发布")
LOCAL_TZ = ZoneInfo("Asia/Shanghai")

# 一个模块挂多个探测时，取最坏的那个当整体状态。
SEVERITY = {"ok": 0, "off": 1, "unknown": 2, "warn": 3, "error": 4}

PLATFORM_NAME = {"douyin": "抖音", "bilibili": "B站", "kuaishou": "快手", "xiaohongshu": "小红书"}


# ---------------------------------------------------------------- 小工具 --
def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(ts: datetime | None) -> str | None:
    return ts.isoformat().replace("+00:00", "Z") if ts else None


def since(ts: datetime | None) -> str:
    """「3 分钟前」这种。给人看的，不给机器比。"""
    if ts is None:
        return "从没"
    secs = (now() - ts).total_seconds()
    if secs < 90:
        return "刚刚"
    if secs < 3600:
        return f"{int(secs // 60)} 分钟前"
    if secs < 2 * 86400:
        return f"{int(secs // 3600)} 小时前"
    return f"{int(secs // 86400)} 天前"


def span(ts: datetime | None) -> str:
    """从 ts 到现在有多久，不带「前」。"""
    if ts is None:
        return "?"
    secs = max((now() - ts).total_seconds(), 60)
    if secs < 3600:
        return f"{int(secs // 60)} 分钟"
    if secs < 2 * 86400:
        return f"{int(secs // 3600)} 小时"
    return f"{int(secs // 86400)} 天"


def parse_time(value) -> datetime | None:
    """ISO 字符串、@秒、毫秒/秒时间戳、systemd 的文本时间，都认。"""
    if value in (None, "", 0, "0", "n/a"):
        return None
    if isinstance(value, (int, float)):
        secs = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(secs, timezone.utc)
    text = str(value).strip()
    m = re.fullmatch(r"@(\d+)", text)
    if m:
        return datetime.fromtimestamp(int(m.group(1)), timezone.utc)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    m = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", text)
    if m:
        # 服务器时钟是 UTC，systemctl 打出来的文本时间也是 UTC。
        return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return None


def run(args: list[str], timeout: int = 15) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


# ---------------------------------------------------------------- systemd --
_UNITS: dict[tuple[str, str], dict[str, str]] = {}
_UNIT_PROPS = (
    "LoadState", "ActiveState", "SubState", "Result", "ExecMainStatus",
    "ExecMainStartTimestamp", "ActiveEnterTimestamp", "LastTriggerUSec", "NextElapseUSecRealtime",
    "UnitFileState",
)


def unit(name: str, scope: str = "user") -> dict[str, str]:
    key = (scope, name)
    if key not in _UNITS:
        base = ["systemctl"] + (["--user"] if scope == "user" else []) + ["show", name]
        props = [arg for p in _UNIT_PROPS for arg in ("-p", p)]
        # --timestamp=unix 让时间戳变成 @秒，免得解析本地化的日期文本；不认这个开关就退回文本。
        text = run(base + ["--timestamp=unix"] + props) or run(base + props)
        _UNITS[key] = dict(line.partition("=")[::2] for line in text.splitlines() if "=" in line)
    return _UNITS[key]


def probe_timer(p: dict) -> dict:
    timer = unit(p["unit"])
    service = unit(p.get("service") or p["unit"].replace(".timer", ".service"))
    if timer.get("LoadState") != "loaded":
        return {"state": "error", "text": f"找不到定时器 {p['unit']}"}
    last = parse_time(service.get("ExecMainStartTimestamp")) or parse_time(timer.get("LastTriggerUSec"))
    base = {"last_run": iso(last), "next_run": iso(parse_time(timer.get("NextElapseUSecRealtime")))}
    if timer.get("ActiveState") != "active":
        return {**base, "state": "off", "text": "定时器没开"}
    if service.get("ActiveState") in {"activating", "active", "reloading"} and service.get("SubState") not in {"exited", "dead"}:
        return {**base, "state": "ok", "text": f"正在跑（已 {span(last)}）"}
    if service.get("Result") not in (None, "", "success"):
        return {
            **base,
            "state": "error",
            "text": f"上次跑失败了（{service.get('Result')}，退出码 {service.get('ExecMainStatus') or '?'}）",
        }
    return {**base, "state": "ok", "text": f"{since(last)}跑过，正常" if last else "等第一次运行"}


def probe_service(p: dict) -> dict:
    svc = unit(p["unit"], p.get("scope", "user"))
    if svc.get("LoadState") != "loaded":
        return {"state": "error", "text": f"找不到服务 {p['unit']}"}
    state = svc.get("ActiveState")
    started = parse_time(svc.get("ActiveEnterTimestamp"))
    if state == "active":
        return {"state": "ok", "text": f"运行中（已 {span(started)}）", "last_run": iso(started)}
    if state == "failed":
        return {"state": "error", "text": f"挂了（{svc.get('Result')}）"}
    if state in {"activating", "reloading"}:
        return {"state": "warn", "text": "正在启动"}
    return {"state": "off" if p.get("optional") else "error", "text": "没在运行"}


# ----------------------------------------------------------------- docker --
_CONTAINERS: list[dict] | None = None


def containers() -> list[dict]:
    global _CONTAINERS
    if _CONTAINERS is None:
        rows = []
        for line in run(["docker", "ps", "-a", "--format", "{{json .}}"], timeout=20).splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            row["_labels"] = dict(
                pair.partition("=")[::2] for pair in (row.get("Labels") or "").split(",") if "=" in pair
            )
            rows.append(row)
        _CONTAINERS = rows
    return _CONTAINERS


def probe_docker(p: dict) -> dict:
    names = set(p.get("names") or [])
    pattern = re.compile(p["match"]) if p.get("match") else None
    project = p.get("project")
    found = [
        c for c in containers()
        if c.get("Names") in names
        or (pattern is not None and pattern.search(c.get("Names") or ""))
        or (project and c["_labels"].get("com.docker.compose.project") == project)
    ]
    if not found:
        return {"state": "unknown", "text": "没找到对应的容器"}
    detail = "\n".join(f"{c.get('Names')}：{c.get('Status')}" for c in found)
    optional = set(p.get("optional") or [])
    if any(c.get("State") == "restarting" for c in found):
        return {"state": "error", "text": "有容器在反复重启", "detail": detail}
    down = [c for c in found if c.get("State") != "running" and c.get("Names") not in optional]
    if down:
        return {"state": "error", "text": f"{len(down)} 个容器没在运行", "detail": detail}
    if any("unhealthy" in (c.get("Status") or "") for c in found):
        return {"state": "warn", "text": "健康检查没过", "detail": detail}
    running = sum(1 for c in found if c.get("State") == "running")
    return {"state": "ok", "text": "运行中" if running == 1 else f"{running} 个容器运行中", "detail": detail}


# -------------------------------------------------------------- 网络探测 --
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe_tcp(p: dict) -> dict:
    host, port = p.get("host", "127.0.0.1"), int(p["port"])
    try:
        with socket.create_connection((host, port), timeout=3):
            return {"state": "ok", "text": p.get("text") or f"{host}:{port} 在听"}
    except OSError as exc:
        return {"state": "error", "text": f"{host}:{port} 连不上（{exc.__class__.__name__}）"}


def probe_http(p: dict) -> dict:
    try:
        with _DIRECT.open(p["url"], timeout=6) as res:
            code = res.status
    except urllib.error.HTTPError as exc:
        code = exc.code
    except OSError as exc:
        return {"state": "error", "text": f"接口没响应（{exc.__class__.__name__}）"}
    if 200 <= code < 400:
        return {"state": "ok", "text": p.get("text") or f"接口正常（{code}）"}
    return {"state": "error", "text": f"接口返回 {code}"}


def probe_passive(p: dict) -> dict:
    """没法直接探测、跟着别的模块一起跑的东西（写稿、截图、外部 API），只给一句说明。"""
    return {"state": p.get("state", "ok"), "text": p.get("text", "")}


# ------------------------------------------------------------ 流水线状态 --
def probe_lock(_p: dict) -> dict:
    try:
        info = json.loads(HEAVY_LOCK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "ok", "text": "机器锁空闲"}
    pid = int(info.get("pid") or 0)
    if pid <= 0 or not Path(f"/proc/{pid}").exists():
        return {"state": "ok", "text": "机器锁空闲"}
    return {"state": "ok", "text": f"机器锁：{info.get('who') or '?'} 占着（{span(parse_time(info.get('at')))}）"}


def probe_tuoken(_p: dict) -> dict:
    try:
        version = os.path.basename(os.readlink(TUOKEN / "current"))
    except OSError:
        return {"state": "error", "text": "~/tuoken/current 不是一个有效的软链"}
    return {"state": "ok", "text": f"线上版本 {version}"}


def _manifest() -> dict | None:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _in(container, key: str) -> bool:
    if isinstance(container, dict):
        return bool(container.get(key))
    if isinstance(container, (list, tuple, set)):
        return key in container
    return False


def _published(item: dict, platform: str) -> dict | None:
    rec = (item.get("publish") or {}).get(platform)
    return rec if isinstance(rec, dict) else None


def probe_dispatch(_p: dict) -> dict:
    m = _manifest()
    if m is None:
        return {"state": "warn", "text": "读不到分发清单"}
    platforms = m.get("platforms") or []
    today = now().astimezone(LOCAL_TZ).date()
    waiting = 0
    sent_today = 0
    for item in m.get("items") or []:
        targets = item.get("platforms") or platforms
        if item.get("_待发") and any(not (_published(item, pl) or {}).get("ok") for pl in targets):
            waiting += 1
        for pl in targets:
            rec = _published(item, pl) or {}
            at = parse_time(rec.get("at"))
            if rec.get("ok") and at and at.astimezone(LOCAL_TZ).date() == today:
                sent_today += 1
    names = "、".join(PLATFORM_NAME.get(p, p) for p in platforms)
    return {"state": "ok", "text": f"排队 {waiting} 条 · 今天发出 {sent_today} 次", "detail": f"分发平台：{names}"}


def probe_platform(p: dict) -> dict:
    m = _manifest()
    if m is None:
        return {"state": "unknown", "text": "读不到分发清单"}
    pl = p["platform"]
    last_ok = None
    last_fail = None
    for item in m.get("items") or []:
        rec = _published(item, pl)
        if not rec:
            continue
        at = parse_time(rec.get("at"))
        if rec.get("ok"):
            if at and (last_ok is None or at > last_ok):
                last_ok = at
        elif rec.get("err") and at and (last_fail is None or at > last_fail[0]):
            last_fail = (at, str(rec.get("err"))[:160])
    base = {"last_run": iso(last_ok)}
    if _in(m.get("_停发"), pl):
        return {**base, "state": "off", "text": "停发中（分发清单里标了 _停发）"}
    if pl not in (m.get("platforms") or []):
        return {**base, "state": "off", "text": "不在分发平台清单里"}
    cool = m.get("_平台冷却")
    until = parse_time(cool.get(pl)) if isinstance(cool, dict) else None
    if until and until > now():
        return {**base, "state": "warn", "text": f"限流冷却中，到 {until.astimezone(LOCAL_TZ):%m-%d %H:%M}"}
    if last_fail and (last_ok is None or last_fail[0] > last_ok):
        return {**base, "state": "warn", "text": f"最近一次失败：{last_fail[1]}"}
    return {**base, "state": "ok", "text": f"上次发布成功：{since(last_ok)}" if last_ok else "还没发过"}


def _status_of(item_dir: Path) -> str:
    try:
        head = (item_dir / "index.md").read_text(encoding="utf-8")[:2000]
    except OSError:
        return ""
    m = re.search(r"^status:\s*(\S+)", head, re.M)
    return m.group(1) if m else ""


def _stage_dirs(stage: str) -> list[Path]:
    try:
        # Syncthing 的临时目录以点开头，不算条目。
        return [d for d in (FACTORY / stage).iterdir() if d.is_dir() and not d.name.startswith(".")]
    except OSError:
        return []


def probe_factory(_p: dict) -> dict:
    counts = [(stage.split("-", 1)[1], len(_stage_dirs(stage))) for stage in FACTORY_STAGES]
    return {"state": "ok", "text": " · ".join(f"{name} {n}" for name, n in counts)}


def probe_review(_p: dict) -> dict:
    statuses = [_status_of(d) for d in _stage_dirs("3-待确认")]
    waiting = sum(1 for s in statuses if s == "review")
    approved = sum(1 for s in statuses if s == "approved")
    publish_queue = len(_stage_dirs("4-待发布"))
    text = f"等你确认 {waiting} 条"
    if approved:
        text += f" · 已确认待搬走 {approved} 条"
    if publish_queue:
        text += f" · 待发布 {publish_queue} 条"
    return {"state": "ok", "text": text}


PROBES = {
    "timer": probe_timer,
    "service": probe_service,
    "docker": probe_docker,
    "tcp": probe_tcp,
    "http": probe_http,
    "passive": probe_passive,
    "lock": probe_lock,
    "tuoken": probe_tuoken,
    "dispatch": probe_dispatch,
    "platform": probe_platform,
    "factory": probe_factory,
    "review": probe_review,
}


def evaluate(module: dict) -> dict:
    results = []
    for probe in module.get("probes") or []:
        fn = PROBES.get(probe.get("type"))
        try:
            results.append(fn(probe) if fn else {"state": "unknown", "text": f"不认识的探测类型 {probe.get('type')}"})
        except Exception as exc:  # noqa: BLE001 -- 一个探测出错不能拖垮整张表
            results.append({"state": "unknown", "text": f"探测出错：{exc.__class__.__name__}: {exc}"})
    if not results:
        return {"state": "unknown", "text": ""}
    worst = max(results, key=lambda r: SEVERITY.get(r.get("state"), 2))
    status = {
        "state": worst["state"],
        "text": "；".join(r["text"] for r in results if r.get("text")),
        "last_run": next((r["last_run"] for r in results if r.get("last_run")), None),
        "next_run": next((r["next_run"] for r in results if r.get("next_run")), None),
    }
    details = [r["detail"] for r in results if r.get("detail")]
    if details:
        status["detail"] = "\n".join(details)
    return status


def host_info() -> dict:
    info: dict = {"name": socket.gethostname()}
    try:
        info["load"] = [float(x) for x in Path("/proc/loadavg").read_text().split()[:3]]
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            mem[key] = int(rest.split()[0])
        total = mem.get("MemTotal", 0) / 1048576
        info["mem"] = {"total_gb": round(total, 1), "used_gb": round(total - mem.get("MemAvailable", 0) / 1048576, 1)}
        up = float(Path("/proc/uptime").read_text().split()[0])
        info["uptime"] = f"{int(up // 86400)} 天 {int(up % 86400 // 3600)} 小时"
    except (OSError, ValueError, IndexError):
        pass
    disk = shutil.disk_usage("/")
    info["disk"] = {"total_gb": round(disk.total / 1e9), "used_gb": round(disk.used / 1e9)}
    return info


def main() -> int:
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    modules = []
    for module in registry.get("modules") or []:
        out = {k: v for k, v in module.items() if k != "probes"}
        out["status"] = evaluate(module)
        # 模块背后的定时器开没开、开机会不会自己起来：流程图上的开关按这个画。
        timers = [p["unit"] for p in module.get("probes") or [] if str(p.get("unit", "")).endswith(".timer")]
        if timers:
            out["timers"] = [
                {"unit": t, "active": unit(t).get("ActiveState") == "active",
                 "enabled": unit(t).get("UnitFileState") == "enabled"}
                for t in timers
            ]
        modules.append(out)
    snapshot = {
        "generated_at": iso(now()),
        "host": host_info(),
        "lines": registry.get("lines") or [],
        "modules": modules,
        "edges": registry.get("edges") or [],
        # 「产线流程图」页的排版（画哪几条线、哪些模块不画进图）。这里不解释它，原样带过去。
        "map": registry.get("map") or {},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_name(OUT.name + ".tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
