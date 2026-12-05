#!/usr/bin/env python3
"""InfoHub 工作台助手 -- the host side of the CreateHub workbench buttons.

The API container cannot reach beatreel (it listens on the host's 127.0.0.1),
cannot drive a browser for platform logins and cannot toggle systemd units, so
a workbench button records an ops_request and this long-running service does
the work on the host:

    every 5 s    GET  /api/workbench/ops/next          -> one request, or nothing
                 run it (fixed list of actions, below)
                 POST /api/workbench/ops/<id>/result
    every 10 min refresh the beatreel status/template list/model config, so the
                 pages are never stale even when nobody clicks anything

2026-10-09: the old content-factory state machine and the tutorial-library
actions are gone (the stage desk is in the database now, api/desk.py).
2026-10-10: platform logins, login checks and article publishing moved to the
browser container (app/modules/browser); this runner no longer touches
social-auto-upload. The API only hands it the actions in its own domain.

Nothing here spends money: no model calls, no rendering. (Listing a
gateway's models and editing beatreel's config are free.) The paid work stays
behind infohub-create (the video runner), which the user switches on and off.
Standard library only, same as create_runner.py.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

API = os.environ.get("INFOHUB_API", "http://127.0.0.1:8100/api").rstrip("/")
TOKEN = os.environ.get("INFOHUB_AUTH_TOKEN", "").strip()
BEATREEL = os.environ.get("BEATREEL_API", "http://127.0.0.1:7788/api/v1").rstrip("/")
# 容器部署时 beatreel 听 0.0.0.0，要口令（compose 的 engine 服务）；宿主机上只听 127.0.0.1，不用。
BEATREEL_TOKEN = os.environ.get("BEATREEL_API_TOKEN", "").strip()
# container = 跑在 compose 的 maker 服务里：没有 systemd，「出片总开关」是一个标记文件（ops/engine/maker.py 认它）。
RUNNER_MODE = os.environ.get("INFOHUB_RUNNER_MODE", "host")
BEATREEL_KEYS = Path(os.environ.get("BEATREEL_KEYS", str(Path.home() / ".config/beatreel/keys.env")))
# 网页能改的 beatreel 配置：只有选模型用得到的这几项。和 api/workbench.py 的
# BEATREEL_EDITABLE 是同一张表 —— API 收请求时验过一次，这里交给 beatreel 前再验一次。
BEATREEL_MODEL_KEYS = {
    "llm": ("provider", "baseUrl", "model"),
    "image": ("provider", "baseUrl", "model", "size"),
    "tts": ("provider", "baseUrl", "model", "voice", "rate"),
    "video": ("provider", "baseUrl", "model", "resolution"),
}
# 资产目录：和 docker-compose 的 INFOHUB_STORE 是同一个，默认仓库里的 ./store。
STORE_DEFAULT = str(Path(__file__).resolve().parent.parent / "store")
# oss:private-begin
STORE_DEFAULT = str(Path.home() / "Project/Store/infohub")
# oss:private-end
STORE = Path(os.environ.get("INFOHUB_STORE", STORE_DEFAULT))
FACTORY = Path(os.environ.get("CF_FACTORY", str(STORE / "factory")))
STATUS = STORE / "createhub" / "_status"
PIPELINE = Path(__file__).resolve().parent.parent / "pipeline"
POLL = 5
REFRESH_EVERY = 600
def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} ops-runner: {msg}", flush=True)


def api(path: str, *, method: str = "GET", body: dict | None = None, base: str = API, timeout: int = 30) -> dict:
    req = urllib.request.Request(
        base + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    if TOKEN and base == API:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    if BEATREEL_TOKEN and base == BEATREEL:
        req.add_header("Authorization", f"Bearer {BEATREEL_TOKEN}")
    # 本机接口，不走系统代理。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as res:
        return json.loads(res.read().decode() or "{}")


def run(cmd: list[str], *, timeout: int, env: dict | None = None, cwd: Path | None = None) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)
    except subprocess.TimeoutExpired:
        return False, f"超过 {timeout // 60} 分钟没跑完，已中止"
    except OSError as exc:
        return False, f"起不来：{exc}"
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    return p.returncode == 0, out[-4000:] or f"退出码 {p.returncode}"


# ------------------------------------------------------------------ actions
def _key_env_names() -> list[str]:
    """beatreel 的 keys.env 里配了哪些密钥变量 —— **只要名字**，值永远不出这台机器。

    网页的模型设置里，密钥只能选成 `env:NAME` 引用：换生图服务商时，
    跟着换成那家的变量名，而不是把密钥本身经过 InfoHub 传一遍。
    """
    names: list[str] = []
    try:
        for line in BEATREEL_KEYS.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)", line)
            if m and m.group(2).strip().strip("'\""):
                names.append(m.group(1))
    except OSError:
        pass
    return names


def _model_config(cfg: dict) -> dict:
    """beatreel 配置里和模型有关的四段。密钥只留 env: 引用，内联的密钥只说「已填」。"""
    out: dict = {}
    for section, keys in BEATREEL_MODEL_KEYS.items():
        cur = cfg.get(section) or {}
        sec = {k: cur.get(k) for k in keys if k in cur}
        key = str(cur.get("apiKey") or "")
        sec["apiKey"] = key if key.startswith("env:") or not key else "(已填，写在 beatreel 配置里)"
        out[section] = sec
    return out


def beatreel_status() -> tuple[bool, str]:
    """beatreel 活着没有、什么版本、有哪些模板、模型怎么配的，写成 _status/beatreel.json 给网页读。"""
    data: dict = {"checked_at": datetime.now().astimezone().isoformat()}
    try:
        data["health"] = api("/health", base=BEATREEL, timeout=8)
        data["templates"] = [
            {k: t.get(k) for k in ("id", "name", "tagline", "category", "aspect")}
            for t in api("/templates", base=BEATREEL, timeout=20)
        ]
        jobs = api("/jobs", base=BEATREEL, timeout=20)
        data["jobs"] = [
            {k: j.get(k) for k in ("id", "state", "title", "topic", "template", "createdAt", "endedAt")}
            for j in (jobs if isinstance(jobs, list) else [])[:10]
        ]
        ok = True
    except (urllib.error.URLError, OSError, ValueError) as exc:
        data["error"] = f"连不上 beatreel（{BEATREEL}）：{exc}"
        ok = False
    if ok:
        # 模型设置是后加的：老版本的 beatreel 没有这两个接口，不能因此把整份状态判成失败。
        try:
            data["config"] = _model_config(api("/config", base=BEATREEL, timeout=10))
            presets = api("/presets", base=BEATREEL, timeout=10)
            data["presets"] = {k: presets.get(k) for k in ("llm", "tts", "image", "imageDefaults", "video")}
            data["key_envs"] = _key_env_names()
        except (urllib.error.URLError, OSError, ValueError) as exc:
            data["config_error"] = f"读不到 beatreel 的模型配置：{exc}"
    STATUS.mkdir(parents=True, exist_ok=True)
    tmp = STATUS / "beatreel.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATUS / "beatreel.json")
    return ok, data.get("error") or f"beatreel {data['health'].get('version', '?')}，{len(data['templates'])} 个模板"


def _clean_sections(p: dict) -> dict:
    """请求里的配置只留白名单里的段和键；密钥只收 env:NAME 引用或空。"""
    out: dict = {}
    for section, keys in BEATREEL_MODEL_KEYS.items():
        sec = p.get(section)
        if not isinstance(sec, dict):
            continue
        clean = {k: sec[k] for k in keys if k in sec}
        if "apiKey" in sec:
            key = str(sec["apiKey"] or "")
            if key and not re.fullmatch(r"env:[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError(f"{section}.apiKey 只能写成 env:变量名")
            clean["apiKey"] = key
        if clean:
            out[section] = clean
    return out


def beatreel_config(p: dict) -> tuple[bool, str]:
    """把网页上改的模型写进 beatreel 的配置（PUT /config 按段合并，没提到的键原样保留）。"""
    body = _clean_sections(p)
    if not body:
        return False, "没有要改的项"
    api("/config", method="PUT", body=body, base=BEATREEL, timeout=20)
    beatreel_status()
    changed = "，".join(f"{s}.{k} = {v if v != '' else '（空）'}" for s, sec in body.items() for k, v in sec.items())
    return True, f"已改 beatreel：{changed}。下一条 beatreel 任务开始用。"


def beatreel_models(p: dict) -> tuple[bool, str]:
    """问 beatreel：按这一段的配置（服务商、地址、密钥），能选哪些模型。结果是一段 JSON。"""
    section = p.get("section")
    if section not in ("llm", "image"):
        return False, "只有 llm 和 image 能列模型"
    body: dict = {"section": section}
    body.update(_clean_sections({section: p.get(section) or {}}))
    res = api("/models", method="POST", body=body, base=BEATREEL, timeout=40)
    if not res.get("ok"):
        return False, json.dumps({"error": res.get("error") or "beatreel 没说原因"}, ensure_ascii=False)
    ids = [m.get("id") for m in res.get("models") or [] if m.get("id")]
    # 结果栏最多存 8000 字；网关上几百个模型时截一截，够挑了。
    out = {"models": ids, "total": res.get("total"), "filtered": res.get("filtered")}
    while len(json.dumps(out, ensure_ascii=False)) > 7800 and out["models"]:
        out["models"] = out["models"][:-20]
        out["truncated"] = True
    return True, json.dumps(out, ensure_ascii=False)


# 自己的清单（modules.json，不进开源版）优先；没有就用仓库里的通用示例。
MODULES_JSON = next((p for p in (PIPELINE / "system" / "modules.json", PIPELINE / "system" / "modules.example.json")
                     if p.is_file()), PIPELINE / "system" / "modules.example.json")
COLLECT = PIPELINE / "system" / "collect.py"


def _registered_timers() -> set[str]:
    """modules.json 里登记过的定时器：网页上能开关的只有这些。"""
    try:
        reg = json.loads(MODULES_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {
        str(p.get("unit"))
        for m in reg.get("modules") or []
        for p in m.get("probes") or []
        if str(p.get("unit", "")).endswith(".timer")
    }


def unit_set(p: dict) -> tuple[bool, str]:
    """开 = enable --now（现在开、开机也开），关 = disable --now（现在停、开机也不起）。

    只 stop 不 disable 的话，机器一重启定时器又自己起来——2026-09-27 停掉的那 7 个就是这样：
    停着，但一直是 enabled。改完立刻跑一次采集器，流程图上的状态马上对得上。
    """
    name = str(p.get("unit") or "")
    on = bool(p.get("on"))
    if RUNNER_MODE == "container":
        # 容器部署没有 systemd：只有出片这一个开关，落成 maker 认的标记文件。
        if name != "infohub-create.timer":
            return False, f"容器部署里没有 {name} 这个定时器"
        flag = STORE / "createhub" / "_status" / "create.paused"
        flag.parent.mkdir(parents=True, exist_ok=True)
        if on:
            flag.unlink(missing_ok=True)
        else:
            flag.write_text("paused from the web UI\n", encoding="utf-8")
        return True, f"出片{'打开' if on else '暂停'}了（容器部署：{flag}）"
    if name not in _registered_timers():
        return False, f"{name} 不在 modules.json 登记的定时器里，不能从网页开关"
    ok, out = run(["systemctl", "--user", "enable" if on else "disable", "--now", name], timeout=30)
    if not ok:
        return False, f"systemctl 失败：{out[-300:]}"
    run(["python3", str(COLLECT)], timeout=120)
    state = subprocess.run(["systemctl", "--user", "is-active", name], capture_output=True, text=True).stdout.strip()
    return True, f"{name} 已{'打开' if on else '关掉'}（现在 {state}）"


ACTIONS = {
    "beatreel_status": lambda p: beatreel_status(),
    "beatreel_config": beatreel_config,
    "beatreel_models": beatreel_models,
    "unit_set": unit_set,
}


def handle(job: dict) -> None:
    fn = ACTIONS.get(job["action"])
    started = time.monotonic()
    try:
        ok, out = fn(job.get("payload") or {}) if fn else (False, f"不认识的动作 {job['action']}")
    except Exception as exc:  # noqa: BLE001 -- the request must hear about it
        ok, out = False, f"出错：{exc}"
    log(f"#{job['id']} {job['action']} {'ok' if ok else 'FAILED'} in {time.monotonic() - started:.1f}s: {out[:200]}")
    api(f"/workbench/ops/{job['id']}/result", method="POST", body={"ok": ok, "result": out})


def main() -> int:
    log(f"started (api {API}, beatreel {BEATREEL}, store {STORE})")
    last_refresh = 0.0
    while True:
        if time.monotonic() - last_refresh > REFRESH_EVERY:
            last_refresh = time.monotonic()
            for name, fn in (("beatreel", beatreel_status),):
                ok, out = fn()
                if not ok:
                    log(f"periodic {name} refresh failed: {out[:300]}")
        try:
            job = api("/workbench/ops/next").get("job")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            log(f"claim failed: {exc}")
            time.sleep(30)
            continue
        if job:
            try:
                handle(job)
            except (urllib.error.URLError, OSError, ValueError) as exc:
                log(f"result submit failed for #{job['id']}: {exc}")
            continue
        # 有人在网页上操作登录画面时一秒领一次活，不然点一下要等五秒才有反应。
        time.sleep(POLL)


if __name__ == "__main__":
    sys.exit(main())
