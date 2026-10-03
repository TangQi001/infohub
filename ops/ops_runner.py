#!/usr/bin/env python3
"""InfoHub 工作台助手 -- the host side of the CreateHub workbench buttons.

The API container mounts the factory and the tutorial library read-only and
cannot run the Node pipeline, so a workbench button records an ops_request
and this long-running service does the work on the host:

    every 5 s    GET  /api/workbench/ops/next          -> one request, or nothing
                 run it (fixed list of actions, below)
                 POST /api/workbench/ops/<id>/result
    every 10 min refresh the tutorial index + per-unit previews, and the
                 beatreel status/template list, so the pages are never stale
                 even when nobody clicks anything

Nothing here spends money: no model calls, no rendering. The paid work stays
behind infohub-create (the video runner), which the user switches on and off.
Standard library only, same as report_runner.py / create_runner.py.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

API = os.environ.get("INFOHUB_API", "http://127.0.0.1:8100/api").rstrip("/")
TOKEN = os.environ.get("INFOHUB_AUTH_TOKEN", "").strip()
BEATREEL = os.environ.get("BEATREEL_API", "http://127.0.0.1:7788/api/v1").rstrip("/")
STORE = Path(os.environ.get("INFOHUB_STORE", str(Path.home() / "Project/Store/infohub")))
FACTORY = Path(os.environ.get("CF_FACTORY", str(STORE / "factory")))
STATUS = STORE / "createhub" / "_status"
PIPELINE = Path(__file__).resolve().parent.parent / "pipeline"
LIBRARY_TOOL = PIPELINE / "content-factory" / "tutorial-library.mjs"
WEB_TUTORIALS = PIPELINE / "content-factory" / "web-tutorials.mjs"
POLL = 5
REFRESH_EVERY = 600
STAGES = ("1-稿件", "2-出片中", "3-待确认", "4-待发布", "5-已发布")
# 和 api/workbench.py 的 FACTORY_TRANSITIONS 是同一张表。API 收请求时验过一次，
# 这里落盘前对着**磁盘上现在的状态**再验一次：排队这几秒里状态机可能已经把它搬走或改了。
TRANSITIONS = {
    ("1-稿件", "draft"): {"done"},
    ("1-稿件", "done"): {"draft"},
    ("2-出片中", "failed"): {"rendering"},
    ("3-待确认", "review"): {"approved", "done"},
    ("3-待确认", "approved"): {"review"},
}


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
    # 本机接口，不走系统代理。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as res:
        return json.loads(res.read().decode() or "{}")


def run(cmd: list[str], *, timeout: int, env: dict | None = None) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return False, f"超过 {timeout // 60} 分钟没跑完，已中止"
    except OSError as exc:
        return False, f"起不来：{exc}"
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    return p.returncode == 0, out[-4000:] or f"退出码 {p.returncode}"


# ------------------------------------------------------------------ actions
def library_refresh() -> tuple[bool, str]:
    STATUS.mkdir(parents=True, exist_ok=True)
    return run(
        ["node", str(LIBRARY_TOOL), "--write", str(STATUS / "tutorials.json"),
         "--units", str(STATUS / "tutorial-units")],
        timeout=300,
    )


def web_tutorials() -> tuple[bool, str]:
    # 和 wb-web-tutorials.service 一样的环境：国内站直连（系统代理到不了国内站），
    # 拉上游教程仓库时脚本自己临时挂代理。
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env[k] = ""
    env["NO_PROXY"] = env["no_proxy"] = "*"
    ok, out = run(["node", str(WEB_TUTORIALS)], timeout=30 * 60, env=env)
    if ok:
        library_refresh()
    return ok, out


def beatreel_status() -> tuple[bool, str]:
    """beatreel 活着没有、什么版本、有哪些模板，写成 _status/beatreel.json 给网页读。"""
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
    STATUS.mkdir(parents=True, exist_ok=True)
    tmp = STATUS / "beatreel.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATUS / "beatreel.json")
    return ok, data.get("error") or f"beatreel {data['health'].get('version', '?')}，{len(data['templates'])} 个模板"


def _item(stage: str, slug: str) -> Path:
    if stage not in STAGES or not slug or "/" in slug or slug.startswith("."):
        raise ValueError("阶段或稿件名不合法")
    d = FACTORY / stage / slug
    if not (d / "index.md").is_file():
        raise ValueError(f"{stage}/{slug} 不在了（多半是状态机已经把它搬走了），什么都没改")
    return d


def _status_of(text: str) -> str:
    m = re.search(r"^status:\s*(\S+)", text.split("\n---", 1)[0], re.M)
    return m.group(1) if m else ""


def _keep_history(d: Path, text: str) -> None:
    """改之前留一份：网页上一个误点不该把人写了半天的稿子弄没。"""
    hist = d / "_历史"
    hist.mkdir(exist_ok=True)
    (hist / f"index-{datetime.now():%Y%m%d-%H%M%S-%f}.md").write_text(text, encoding="utf-8")


def factory_status(p: dict) -> tuple[bool, str]:
    d = _item(p.get("stage", ""), p.get("slug", ""))
    text = (d / "index.md").read_text(encoding="utf-8")
    now = _status_of(text)
    want = p.get("status", "")
    if want not in TRANSITIONS.get((p["stage"], now), set()):
        return False, f"现在的状态是 {now or '空'}，不能改成 {want}（网页上看到的可能已经过时）"
    head, sep, rest = text.partition("\n---")
    if re.search(r"^status:.*$", head, re.M):
        head = re.sub(r"^status:.*$", f"status: {want}", head, count=1, flags=re.M)
    else:
        head = head.rstrip() + f"\nstatus: {want}"
    _keep_history(d, text)
    (d / "index.md").write_text(head + sep + rest, encoding="utf-8")
    return True, f"{p['stage']}/{p['slug']}：{now} → {want}"


def factory_write(p: dict) -> tuple[bool, str]:
    d = _item(p.get("stage", ""), p.get("slug", ""))
    new = str(p.get("text") or "")
    if not new.startswith("---"):
        return False, "开头的 --- 属性块不能删"
    old = (d / "index.md").read_text(encoding="utf-8")
    if _status_of(old) not in ("draft", "review", "done"):
        return False, f"状态已经是 {_status_of(old)}，不能再改正文"
    if _status_of(new) != _status_of(old):
        return False, "正文里的 status 和磁盘上的不一样：改状态请用按钮，别在正文里改"
    _keep_history(d, old)
    tmp = d / ".index.md.tmp"
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(d / "index.md")
    return True, f"{p['stage']}/{p['slug']} 已保存（旧版在 _历史/）"


ACTIONS = {
    "library_refresh": lambda p: library_refresh(),
    "web_tutorials": lambda p: web_tutorials(),
    "beatreel_status": lambda p: beatreel_status(),
    "factory_status": factory_status,
    "factory_write": factory_write,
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
            for name, fn in (("library", library_refresh), ("beatreel", beatreel_status)):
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
        time.sleep(POLL)


if __name__ == "__main__":
    sys.exit(main())
