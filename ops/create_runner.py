#!/usr/bin/env python3
"""InfoHub CreateHub runner -- the host side of video generation.

Same split as report_runner.py: the API and worker are containers, the video
agent is a host binary (`pi` driving the local Video Auto Runtime with the
user's model credentials), and the create_tasks table is the queue between
them. Standard library only, on purpose -- see report_runner.py for the full
rationale.

    every 2 min   GET  /api/createhub/tasks/jobs/next   -> one task, or nothing
                  render ops/createhub/video-task.md + segment note
                  per segment: pi -p --model <model> --name create-<slug>-s<N>
                  (up to 8 short sessions; run-state.json carries the phase)
                  copy ~/.local/share/video-auto-runtime/build/<slug>/
                       media/rough-cut.mp4 -> $INFOHUB_STORE/createhub/<slug>/
                  POST /api/createhub/tasks/<id>/result -> stored, or the failure

Cost discipline: one task at a time (the daily pipeline already runs its own
batch), and a per-day cap on daily-report videos so a generous star streak
cannot stack unbounded paid sessions behind a report day.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DEFAULT_API = os.environ.get("INFOHUB_API", "http://127.0.0.1:8100/api")
TOKEN = os.environ.get("INFOHUB_AUTH_TOKEN", "").strip()
PI = os.environ.get("INFOHUB_PI", "pi")
MODEL = os.environ.get("INFOHUB_CREATE_MODEL", "opencode/deepseek-v4-flash:low")
SEGMENTS = int(os.environ.get("INFOHUB_CREATE_SEGMENTS", "8") or 8)
PER_SEGMENT_TIMEOUT = int(os.environ.get("INFOHUB_CREATE_TIMEOUT", "7200"))
RETRIES = int(os.environ.get("INFOHUB_CREATE_RETRY", "1"))
RETRY_BACKOFF = int(os.environ.get("INFOHUB_CREATE_BACKOFF", "120"))
# Daily-report videos per local day, counted at claim time by the API.
# 0 disables daily videos entirely; material videos are not capped.
DAILY_LIMIT = int(os.environ.get("INFOHUB_CREATE_DAILY_LIMIT", "4"))
CLAIM_TIMEOUT = int(os.environ.get("INFOHUB_CREATE_CLAIM_TIMEOUT", str(3 * 60 * 60)))
LOCAL_TZ = ZoneInfo(os.environ.get("INFOHUB_CREATE_TZ", "Asia/Shanghai"))
RUNTIME_BUILD = Path(
    os.environ.get("VIDEO_RUNTIME_BUILD", str(Path.home() / ".local/share/video-auto-runtime/build"))
)
STORE = Path(os.environ.get("INFOHUB_STORE", str(Path.home() / "Project/Store/infohub")))
# The daily batch takes its flock under the same directory; sharing the lock
# name is wrong (it would serialise us against the daily batch), so this is a
# distinct lock -- but it lives in the same place for the same reason.
LOCK_PATH = Path(
    os.environ.get(
        "INFOHUB_CREATE_LOCK",
        str(Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "createhub.lock"),
    )
)
TEMPLATE = Path(__file__).resolve().parent / "createhub" / "video-task.md"
SEGMENT_NOTE = Path(__file__).resolve().parent / "createhub" / "segment-note.md"

logging_setup = False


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


def project_phase(slug: str) -> str | None:
    state = RUNTIME_BUILD / slug / "run-state.json"
    try:
        return (json.loads(state.read_text()) or {}).get("phase")
    except (OSError, ValueError):
        return None


def render_prompt(job: dict) -> str:
    text = TEMPLATE.read_text()
    text = (
        text.replace("{{SOURCE}}", job.get("source") or "InfoHub")
        .replace("{{TITLE}}", job.get("title") or "(无标题)")
        .replace("{{URL}}", job.get("url") or "（无链接，使用补充信息中的内容）")
        .replace("{{EXTRA}}", (job.get("extra") or "无").strip() or "无")
        .replace("{{SLUG}}", job["slug"])
    )
    if SEGMENTS > 0 and SEGMENT_NOTE.exists():
        text += "\n" + SEGMENT_NOTE.read_text()
    return text


def ffprobe_duration(video: Path) -> int | None:
    for candidate in (
        Path.home() / ".pi/agent/bin/ffprobe",
        "ffprobe",
    ):
        try:
            out = subprocess.run(
                [str(candidate), "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(video)],
                capture_output=True, text=True, timeout=60,
            )
            if out.returncode == 0 and out.stdout.strip():
                return int(float(out.stdout.strip()))
        except (OSError, subprocess.TimeoutExpired, ValueError):
            continue
    return None


def finalize_video(slug: str) -> Path | None:
    src = RUNTIME_BUILD / slug / "media" / "rough-cut.mp4"
    if not src.is_file():
        return None
    dest_dir = STORE / "createhub" / slug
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
    """Drive the pipeline for one task. Returns the result POST body."""
    slug = job["slug"]
    prompt = render_prompt(job)
    attempts = RETRIES + 1
    for attempt in range(1, attempts + 1):
        stall = 0
        prev_phase = project_phase(slug)
        total = SEGMENTS if SEGMENTS > 0 else 1
        for seg in range(1, total + 1):
            if project_phase(slug) == "FINALIZED":
                break
            print(f"[create-runner]   {slug} segment {seg}/{total} start", file=log_file, flush=True)
            proc = subprocess.run(
                ["timeout", str(PER_SEGMENT_TIMEOUT), PI, "-p",
                 "--model", MODEL, "--name", f"create-{slug}-s{seg}",
                 prompt],
                stdout=log_file, stderr=subprocess.STDOUT,
            )
            print(
                f"[create-runner]   {slug} segment {seg} rc={proc.returncode} "
                f"phase={project_phase(slug)}",
                file=log_file, flush=True,
            )
            cur = project_phase(slug)
            if cur == "FINALIZED":
                break
            if cur == prev_phase:
                stall += 1
                if stall >= 2:
                    print(
                        f"[create-runner]   {slug} stalled at {cur} for 2 segments",
                        file=log_file, flush=True,
                    )
                    break
            else:
                stall = 0
            prev_phase = cur
            time.sleep(45)

        final = project_phase(slug)
        if final == "FINALIZED":
            video = finalize_video(slug)
            if video is None:
                return {"error": f"FINALIZED 但找不到成片：{RUNTIME_BUILD / slug / 'media/rough-cut.mp4'}"}
            return {
                "video_path": str(video),
                "final_phase": final,
                "duration_seconds": ffprobe_duration(video),
                "model": MODEL,
            }
        print(
            f"[create-runner]   attempt {attempt} ended at phase={final}: {slug}",
            file=log_file, flush=True,
        )
        if attempt <= RETRIES:
            time.sleep(RETRY_BACKOFF * (2 ** (attempt - 1)))
    phase = project_phase(slug) or "unknown"
    return {"error": f"未能 FINALIZED（最后 phase={phase}），日志见 logs/create/<slug>.log"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()

    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK_PATH, "w")  # noqa: SIM115 -- lives for the whole run
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("another create-runner is already working; exiting")
        return 0

    log_dir = Path(__file__).resolve().parent.parent / "logs" / "create"
    log_dir.mkdir(parents=True, exist_ok=True)

    while True:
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
            return 0

        kind = job.get("kind")
        slug = job["slug"]
        task_id = job["id"]
        log(f"claimed #{task_id} [{kind}] {slug}")

        log_file = open(log_dir / f"{slug}.log", "a", encoding="utf-8")  # noqa: SIM115
        try:
            result = produce(job, log_file)
        except Exception as exc:  # noqa: BLE001 -- the queue must hear about it
            result = {"error": f"runner 异常：{exc}"}
            print(f"[create-runner]   EXCEPTION {exc}", file=log_file, flush=True)
        finally:
            log_file.close()

        body = {
            "video_path": result.get("video_path"),
            "final_phase": result.get("final_phase"),
            "duration_seconds": result.get("duration_seconds"),
            "model": result.get("model"),
            "error": result.get("error"),
        }
        try:
            api_request(f"/createhub/tasks/{task_id}/result", method="POST", body=body)
            if result.get("error"):
                _fail(f"#{task_id} {slug}: {result['error']}")
            else:
                log(f"done #{task_id} {slug} -> {result['video_path']}")
        except (urllib.error.HTTPError, urllib.error.URLError, OSError) as exc:
            _fail(f"result submit failed for #{task_id}: {exc}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
