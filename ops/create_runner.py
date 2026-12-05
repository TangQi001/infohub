#!/usr/bin/env python3
"""InfoHub CreateHub runner -- the host side of video generation.

The API and worker are containers; the queue between them and the renderer is
the create_tasks table. Rendering is done by the optional beatreel engine
(a separate service), reached through the adapter
`pipeline/engines/beatreel.mjs`. Standard library only, on purpose: this runs
from a systemd timer as the login user, and a runner that needs a virtualenv
breaks the first time the virtualenv moves.

    every 2 min   GET  /api/createhub/tasks/jobs/next   -> one task, or nothing
                  node pipeline/engines/beatreel.mjs --material <json>
                       (last stdout line = finished mp4; exit 3 = material too thin,
                        exit 75 = machine busy, try later)
                  copy the mp4 -> $INFOHUB_STORE/createhub/<slug>/<slug>.mp4
                  POST /api/createhub/tasks/<id>/result -> stored, or the failure

2026-10-09: the old engine (pi writing + tuoken rendering, and before that the
Video Auto runtime) is gone; beatreel is the only engine (docs/modules.md, M5).

Cost discipline: one task at a time, and a per-day cap on daily-report videos so
a generous star streak cannot stack unbounded paid renders behind a report day.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DEFAULT_API = os.environ.get("INFOHUB_API", "http://127.0.0.1:8100/api")
TOKEN = os.environ.get("INFOHUB_AUTH_TOKEN", "").strip()
# Daily-report videos per local day, counted at claim time by the API.
# 0 disables daily videos entirely; material videos are not capped.
DAILY_LIMIT = int(os.environ.get("INFOHUB_CREATE_DAILY_LIMIT", "4"))
CLAIM_TIMEOUT = int(os.environ.get("INFOHUB_CREATE_CLAIM_TIMEOUT", str(3 * 60 * 60)))
LOCAL_TZ = ZoneInfo(os.environ.get("INFOHUB_CREATE_TZ", "Asia/Shanghai"))
# 资产目录：和 docker-compose 的 INFOHUB_STORE 是同一个，默认仓库里的 ./store。
STORE_DEFAULT = str(Path(__file__).resolve().parent.parent / "store")
# oss:private-begin
STORE_DEFAULT = str(Path.home() / "Project/Store/infohub")
# oss:private-end
STORE = Path(os.environ.get("INFOHUB_STORE", STORE_DEFAULT))
LOCK_PATH = Path(
    os.environ.get(
        "INFOHUB_CREATE_LOCK",
        str(Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "createhub.lock"),
    )
)
PIPELINE = Path(__file__).resolve().parent.parent / "pipeline"
BEATREEL_ENTRY = Path(os.environ.get("INFOHUB_BEATREEL_ENTRY", str(PIPELINE / "engines" / "beatreel.mjs")))
# 150 分钟：beatreel 写分镜、生图、配音、渲染一条真实素材的片子，负载高时要一个多小时。
RENDER_TIMEOUT = int(os.environ.get("INFOHUB_FACTORY_TIMEOUT", str(150 * 60)))
# 退 75 = 机器忙（另一件重活占着）。不是这条任务的问题：等一会儿再试，等满了才算失败。
BUSY_RETRIES = int(os.environ.get("INFOHUB_FACTORY_BUSY_RETRIES", "3"))
BUSY_WAIT = int(os.environ.get("INFOHUB_FACTORY_BUSY_WAIT", "420"))

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'backend'))
from app.run_history import record

logging_setup = False
_active_job: dict = {}

def heartbeat_loop(stop):
    while not stop.is_set():
        try:
            api_request('/createhub/runner/heartbeat', method='POST', body=_active_job.copy())
        except Exception as exc:
            log(f'heartbeat failed: {type(exc).__name__}')
        stop.wait(30)



def log(msg: str) -> None:
    global logging_setup
    import logging

    if not logging_setup:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] create-runner: %(message)s",
        )
        logging_setup = True
    logging.getLogger(__name__).info(msg)


def _fail(msg: str) -> None:
    log(f"ERROR {msg}")
    print(f"[create-runner] ERROR: {msg}", file=sys.stderr)


def api_request(path: str, *, method: str = "GET", body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{DEFAULT_API}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    if TOKEN:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    with urllib.request.urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode())


def ffprobe_duration(video: Path) -> int | None:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(video)],
            capture_output=True, text=True, timeout=60,
        )
        if out.returncode == 0 and out.stdout.strip():
            return int(float(out.stdout.strip()))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    return None


def finalize_video(slug: str, src: Path, owner_id: int | None = None) -> Path | None:
    """把成片复制进 store：$INFOHUB_STORE/createhub/<slug>/<slug>.mp4。

    API 容器只读挂着这个目录，「观看成片」（GET /createhub/tasks/<id>/video）读的就是这个路径。
    """
    if not src.is_file():
        return None
    owner = str(owner_id) if isinstance(owner_id, int) and owner_id > 0 else "system"
    dest_dir = STORE / "createhub" / "users" / owner / slug
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{slug}.mp4"
    tmp = dest.with_suffix(".mp4.tmp")
    shutil.copyfile(src, tmp)
    tmp.replace(dest)
    return dest


def claim_url() -> str:
    params = [f"claim_timeout={CLAIM_TIMEOUT}"]
    if DAILY_LIMIT >= 0:
        params.append(f"daily_limit={DAILY_LIMIT}")
        params.append(f"today={datetime.now(LOCAL_TZ).date().isoformat()}")
    return "/createhub/tasks/jobs/next?" + "&".join(params)


def produce(job: dict, log_file) -> dict:
    """把一条任务交给 beatreel 出片，返回要 POST 回去的结果。"""
    slug = job["slug"]
    options = job.get("options") or {}
    material = {
        "slug": slug,
        "owner_id": job.get("owner_id"),
        "task_id": job.get("id"),
        "attempt": job.get("attempt"),
        "kind": job.get("kind") or "material",
        "title": job.get("title") or "",
        "source": job.get("source") or "",
        "url": job.get("url") or "",
        "extra": job.get("extra") or "",
        # 日报任务的 title/url/extra 里都没有正文，适配器要靠这个日期去取当天的日报。
        "report_date": job.get("report_date") or "",
        "origin": job.get("origin") or "",
        # 认领那一刻的设置快照（services/createhub.options_for_task）。
        "options": options,
    }
    if not BEATREEL_ENTRY.exists():
        return {"error": f"出片入口不在：{BEATREEL_ENTRY}"}

    tmpbase = os.environ.get("INFOHUB_RENDER_TMP")
    if tmpbase:
        Path(tmpbase).mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix="createhub-", dir=tmpbase))
    try:
        mat = tmpdir / "material.json"
        mat.write_text(json.dumps(material, ensure_ascii=False, indent=1), encoding="utf-8")

        for attempt in range(1, BUSY_RETRIES + 2):
            print(f"[create-runner]   {slug} → beatreel（第 {attempt} 次）", file=log_file, flush=True)
            try:
                proc = subprocess.run(
                    ["node", str(BEATREEL_ENTRY), "--material", str(mat)],
                    stdout=subprocess.PIPE, stderr=log_file,
                    timeout=RENDER_TIMEOUT, text=True,
                )
            except subprocess.TimeoutExpired:
                return {"error": f"出片跑满 {RENDER_TIMEOUT // 60} 分钟被中止"}

            if proc.returncode == 75:
                if attempt > BUSY_RETRIES:
                    return {"error": f"机器一直被占着（等了 {BUSY_RETRIES} 轮），本次放弃，下轮再来"}
                print(f"[create-runner]   {slug} 机器正忙，{BUSY_WAIT}s 后重试", file=log_file, flush=True)
                time.sleep(BUSY_WAIT)
                continue

            # 3 = 判断素材撑不起一条片子，退回了。这是判断不是故障——
            # 原因在 stdout 最后一行，原样带回队列，别写成「出片失败」。
            if proc.returncode == 3:
                lines = [l.strip() for l in (proc.stdout or "").splitlines() if l.strip()]
                return {"error": "没做：素材撑不起一条片子。" + (lines[-1] if lines else "（没说原因）")}

            if proc.returncode != 0:
                return {"error": f"出片失败（退出码 {proc.returncode}），详见 logs/create/{slug}.log"}
            break

        # 约定：**最后一行**是成片绝对路径；`@@meta ` 开头那一行是文案和发布用的元数据；其余说明都走 stderr。
        lines = [l.strip() for l in (proc.stdout or "").splitlines() if l.strip()]
        if not lines:
            return {"error": "出片退出码 0 但没打印成片路径"}
        produced = Path(lines[-1])
        extra: dict = {}
        for l in lines:
            if l.startswith("@@meta "):
                try:
                    extra = json.loads(l[len("@@meta "):])
                except ValueError:
                    print(f"[create-runner]   {slug} 的 @@meta 不是合法 JSON，文案没交回", file=log_file, flush=True)
        video = finalize_video(slug, produced, job.get('owner_id'))
        if video is None:
            return {"error": f"成片不在 {produced}，或搬进 store 失败"}
        return {
            "video_path": str(video),
            "final_phase": "FINALIZED",
            "duration_seconds": ffprobe_duration(video),
            "model": f"beatreel/{options.get('beatreel_template') or 'auto'}",
            "script": extra.get("script") if isinstance(extra.get("script"), str) else None,
            "meta": extra.get("meta") if isinstance(extra.get("meta"), dict) else None,
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()

    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK_PATH, "w")  # noqa: SIM115 -- lives for the whole run
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("another create-runner is already working; exiting")
        lock.close()
        return 0

    stop_heartbeat = threading.Event()
    thread = threading.Thread(target=heartbeat_loop, args=(stop_heartbeat,), daemon=True)
    thread.start()
    try:
        return run_queue()
    finally:
        stop_heartbeat.set()
        thread.join(timeout=1)
        lock.close()


def run_queue() -> int:
    succeeded = failed = 0
    log_dir = STORE / "app" / "logs" / "create"
    log_dir.mkdir(parents=True, exist_ok=True)

    while True:
        if os.environ.get('INFOHUB_RUNNER_MODE') == 'container' and (STORE / 'createhub/_status/create.paused').exists():
            return 1 if failed and not succeeded else 0
        try:
            claim = api_request(claim_url())
        except urllib.error.HTTPError as exc:
            _fail(f"claim failed: HTTP {exc.code}")
            return 1
        except (urllib.error.URLError, OSError) as exc:
            _fail(f"claim failed: {exc}")
            return 1

        job = claim.get("job")
        if not job:
            return 1 if failed and not succeeded else 0

        kind = job.get("kind")
        slug = job["slug"]
        task_id = job["id"]
        _active_job.update(task_id=task_id, attempt=job.get("attempt"))
        log(f"claimed #{task_id} [{kind}] {slug}")
        job_started = time.monotonic()

        log_file = open(log_dir / f"{slug}.log", "a", encoding="utf-8")  # noqa: SIM115
        try:
            result = produce(job, log_file)
        except Exception as exc:  # noqa: BLE001 -- the queue must hear about it
            result = {"error": f"runner 异常：{exc}"}
            print(f"[create-runner]   EXCEPTION {exc}", file=log_file, flush=True)
        finally:
            log_file.close()

        body = {
            "attempt": job.get("attempt"),
            "video_path": result.get("video_path"),
            "final_phase": result.get("final_phase"),
            "duration_seconds": result.get("duration_seconds"),
            "model": result.get("model"),
            "error": result.get("error"),
            "script": result.get("script"),
            "meta": result.get("meta"),
        }
        try:
            api_request(f"/createhub/tasks/{task_id}/result", method="POST", body=body)
            _active_job.clear()
            try:
                record('infohub-create', 'InfoHub 出片', '认领视频任务并交给 beatreel',
                       ok=0 if result.get('error') else 1, failed=1 if result.get('error') else 0,
                       duration=time.monotonic()-job_started,
                       note=str(result.get('error') or f'完成任务 #{task_id}').replace(TOKEN, '[redacted]') if TOKEN else str(result.get('error') or f'完成任务 #{task_id}'),
                       log_path=os.environ.get('INFOHUB_PUBLIC_STORE', str(STORE)) + '/app/logs/create')
            except OSError as exc:
                log(f'run history failed: {type(exc).__name__}')
            if result.get("error"):
                failed += 1
                _fail(f"#{task_id} {slug}: {result['error']}")
            else:
                succeeded += 1
                log(f"done #{task_id} {slug} -> {result['video_path']}")
        except (urllib.error.HTTPError, urllib.error.URLError, OSError) as exc:
            _fail(f"result submit failed for #{task_id}: {exc}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
