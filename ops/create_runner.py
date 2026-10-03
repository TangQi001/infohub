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
import tempfile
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

# 内容工厂那条线的入口。**2026-09-10 起 CreateHub 走这条，不再走 Video Auto。**
#
# Video Auto 的做法是让 pi 自己驾驶一个八段短会话、五关验证器的阶段机。
# 09-09 到 09-10 实测：同一条任务跑了三轮、每轮三到四小时，一条都没到
# FINALIZED，全停在 SCRIPT_LOCKED——模型在 shot-plan 那步开始返回空响应，
# 而阶段机没有别的路可走，只能一段段耗到上限。
#
# 内容工厂这条反过来：pi 只写一份稿子和一份 plan.mjs，剩下的（逐句 TTS
# 定时间轴、HTML 动效层、按节拍合成、四道闸）由 Node 确定性跑完。
# pi 只有一次机会犯错，而且犯了当场看得见——不用等三小时。
#
# 2026-10-03 起脚本在这个仓库的 pipeline/ 下，不再从 Syncthing 同步树里跑。
PIPELINE = Path(__file__).resolve().parent.parent / "pipeline"
FACTORY = Path(
    os.environ.get(
        "INFOHUB_FACTORY_ENTRY",
        str(PIPELINE / "content-factory" / "from-createhub.mjs"),
    )
)
# 第二个出片引擎：独立的 beatreel（TangQi001/beatreel，服务器上 beatreel.service 常驻）。
# 接口和上面那个入口一模一样（material.json 进、最后一行成片路径出、3 = 没做、75 = 机器忙），
# 所以这里只是「调哪个脚本」的区别。用哪个看设置 createhub_engine（认领时随 options 带来）；
# 网页上传的素材包只有 beatreel 会做：老引擎的写稿提示词只认新闻、日报和教程库。
BEATREEL_ENTRY = Path(os.environ.get("INFOHUB_BEATREEL_ENTRY", str(PIPELINE / "engines" / "beatreel.mjs")))
# 150 分钟：写稿最多重试三次、每次上限 30 分钟，出片那一段在负载高时单渲染就能超过 40 分钟
# （2026-09-13 实测）。原来的 60 分钟会在里面几层超时之前先把整条砍掉。
FACTORY_TIMEOUT = int(os.environ.get("INFOHUB_FACTORY_TIMEOUT", str(150 * 60)))
# 出片和分发共用一把机器锁，分发器每 30 分钟要占十几分钟——撞上是常态，
# 不是故障。撞上就等一会儿再试，等满了才算失败。
BUSY_RETRIES = int(os.environ.get("INFOHUB_FACTORY_BUSY_RETRIES", "3"))
BUSY_WAIT = int(os.environ.get("INFOHUB_FACTORY_BUSY_WAIT", "420"))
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


def finalize_video(slug: str, src: Path | None = None) -> Path | None:
    """把成片搬进 store。src 不给时退回 Video Auto 的老路径。

    给 src 是内容工厂那条线用的：它的成片在内容工厂的条目目录里，
    不在 Video Auto 的 build 目录下。
    """
    src = Path(src) if src else RUNTIME_BUILD / slug / "media" / "rough-cut.mp4"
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
    """把一条任务交给内容工厂 → tuoken 出片，返回要 POST 回去的结果。

    和旧的 Video Auto 版本比，这里**没有阶段机、没有分段、没有 phase 轮询**：
    起一个 node 进程，它要么打印出成片路径，要么非零退出说清为什么。
    失败面因此小得多——旧版最难查的失败是「跑满八段、每段 rc=0、phase 一动
    不动」，那种情况哪儿都没报错，只能靠人去读三小时的日志。
    """
    slug = job["slug"]
    material = {
        "slug": slug,
        "kind": job.get("kind") or "material",
        "title": job.get("title") or "",
        "source": job.get("source") or "",
        "url": job.get("url") or "",
        "extra": job.get("extra") or "",
        # 日报任务的 title/url/extra 里都没有正文，内容工厂要靠这个日期去取当天的日报。
        "report_date": job.get("report_date") or "",
        # 认领那一刻的设置快照：截不截网页、要不要自动上传、传哪几个平台。
        # 由 API 在 jobs/next 里给（services/createhub.py 的 job_options），
        # 老版本 API 不给就是空的，内容工厂按默认走（截图开、自动上传关）。
        "origin": job.get("origin") or "",
        "options": job.get("options") or {},
    }

    use_beatreel = material["kind"] == "upload" or (material["options"].get("engine") == "beatreel")
    entry = BEATREEL_ENTRY if use_beatreel else FACTORY
    if not entry.exists():
        return {"error": f"出片入口不在：{entry}"}

    tmpdir = Path(tempfile.mkdtemp(prefix="createhub-"))
    try:
        mat = tmpdir / "material.json"
        mat.write_text(json.dumps(material, ensure_ascii=False, indent=1), encoding="utf-8")

        # 上一轮是不是「机器正忙」退回来的。是的话下一轮让内容工厂沿用已经写好的稿子：
        # 稿子写完了、外行复述也跑完了，钱付过了，而退 75 是排队冲突不是稿子的问题。
        # 不这么做的话内容工厂每次启动都会把上一版挪开重写一遍（那是 2026-09-13
        # 为修「悄悄沿用旧稿」特意加的，不能去掉）—— 2026-09-22 教程 fe60ac3fd0
        # 一天被整轮重写 4 次，每次一整轮写稿加两轮复述全扔，是当天最大的一笔浪费。
        busy_retry = False
        for attempt in range(1, BUSY_RETRIES + 2):
            cmd = ["node", str(entry), "--material", str(mat)]
            if busy_retry and not use_beatreel:
                cmd.append("--reuse-draft")
            沿用 = "，沿用上一轮的稿子" if busy_retry else ""
            引擎 = "beatreel" if use_beatreel else "内容工厂"
            print(f"[create-runner]   {slug} → {引擎}（第 {attempt} 次{沿用}）", file=log_file, flush=True)
            try:
                proc = subprocess.run(
                    cmd,
                    stdout=subprocess.PIPE, stderr=log_file,
                    timeout=FACTORY_TIMEOUT, text=True,
                )
            except subprocess.TimeoutExpired:
                return {"error": f"内容工厂跑满 {FACTORY_TIMEOUT // 60} 分钟被中止"}

            # 75 = EX_TEMPFAIL：机器锁被分发器占着。不是这条任务的问题，
            # 记成失败的话要人手动重排，而锁十几分钟就放。
            if proc.returncode == 75:
                if attempt > BUSY_RETRIES:
                    return {"error": f"机器一直被占着（等了 {BUSY_RETRIES} 轮），本次放弃，下轮再来"}
                print(f"[create-runner]   {slug} 机器正忙，{BUSY_WAIT}s 后重试（稿子留着下轮沿用）",
                      file=log_file, flush=True)
                busy_retry = True
                time.sleep(BUSY_WAIT)
                continue

            # 3 = pi 判断素材撑不起一条片子，退回了。这是判断不是故障——
            # 原因在 stdout 最后一行，原样带回队列，别写成「出片失败」。
            if proc.returncode == 3:
                lines = [l.strip() for l in (proc.stdout or "").splitlines() if l.strip()]
                return {"error": "没做：素材撑不起一条片子。" + (lines[-1] if lines else "（没说原因）")}

            if proc.returncode != 0:
                return {"error": f"内容工厂出片失败（退出码 {proc.returncode}），详见 logs/create/{slug}.log"}
            break

        # 约定：**最后一行**是成片绝对路径，其余说明都走 stderr。
        lines = [l.strip() for l in (proc.stdout or "").splitlines() if l.strip()]
        if not lines:
            return {"error": "内容工厂退出码 0 但没打印成片路径"}
        produced = Path(lines[-1])
        if not produced.exists():
            return {"error": f"内容工厂说成片在 {produced}，但那儿没有文件"}

        video = finalize_video(slug, produced)
        if video is None:
            return {"error": f"成片搬进 store 失败：{produced}"}
        return {
            "video_path": str(video),
            "final_phase": "FINALIZED",
            "duration_seconds": ffprobe_duration(video),
            "model": f"beatreel/{material['options'].get('beatreel_template') or 'auto'}" if use_beatreel else MODEL,
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# 教程库索引（2026-09-16 加）。InfoHub 容器看不见同步树里的教程素材，由这里认领前刷新一份，
# 写进只读挂给容器的 createhub/_status/（和系统总览的 system.json 同一个位置）。
# 十分钟内写过就不再写：timer 每 2 分钟跑一次，素材库一天也不见得改一次。
TUTORIAL_LIBRARY_TOOL = FACTORY.parent / "tutorial-library.mjs"
TUTORIAL_INDEX = STORE / "createhub" / "_status" / "tutorials.json"


def refresh_tutorial_library() -> None:
    try:
        if TUTORIAL_INDEX.exists() and time.time() - TUTORIAL_INDEX.stat().st_mtime < 600:
            return
        TUTORIAL_INDEX.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            ["node", str(TUTORIAL_LIBRARY_TOOL), "--write", str(TUTORIAL_INDEX)],
            capture_output=True, text=True, timeout=120,
        )
        if proc.returncode != 0:
            log(f"tutorial library refresh failed: {(proc.stderr or proc.stdout).strip()[:300]}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"tutorial library refresh failed: {exc}")


# 模型（2026-09-16 加）：网页上选的模型存在设置里，键名 = model_ 加 models.yaml 的渠道名
# （横杠换下划线）。这里每轮比一次，值不一样才调 apply.mjs 改那一行、重新渲染 models.env。
#
# 为什么放在这个脚本里：容器写不了宿主机上的文件，而 runner 本来就每 2 分钟醒一次、
# 本来就在跟 API 说话。渲染出来的 env 由各个 systemd 单元**下次启动时**读——
# 所以在网页上换完模型，是之后才开始跑的那条任务用新模型，正在跑的那条不受影响。
MODELS_TOOL = FACTORY.parent.parent / "content-pipeline" / "apply.mjs"
# 生效的那份在 ~/.config 下（apply.mjs --set 改的就是它），仓库里的只是默认值。
MODELS_YAML = next(
    (p for p in (Path.home() / ".config/content-pipeline/models.yaml",
                 FACTORY.parent.parent / "content-pipeline" / "models.yaml") if p.exists()),
    Path.home() / ".config/content-pipeline/models.yaml",
)
MODEL_CHANNELS = ("infohub-report", "content-factory-daily", "tuoken-pi")


def _yaml_models() -> dict[str, str]:
    """models.yaml 里每个渠道现在写的是什么。只有「键: 值」一种行，不引 yaml 库（理由见 models.mjs）。"""
    out: dict[str, str] = {}
    try:
        for line in MODELS_YAML.read_text(encoding="utf-8").splitlines():
            body = line.split("#", 1)[0].rstrip()
            if not body.startswith(" ") or ":" not in body:
                continue
            key, _, val = body.partition(":")
            if val.strip():
                out[key.strip()] = val.strip()
    except OSError:
        pass
    return out


def sync_models() -> None:
    if not MODELS_TOOL.exists():
        return
    try:
        raw = api_request("/settings")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log(f"模型同步：读设置失败 {exc}")
        return
    fields = raw if isinstance(raw, list) else (raw.get("fields") or [])
    chosen = {f["key"]: f.get("value") for f in fields if isinstance(f, dict) and f.get("key")}
    current = _yaml_models()
    args: list[str] = []
    for channel in MODEL_CHANNELS:
        want = str(chosen.get("model_" + channel.replace("-", "_")) or "").strip()
        # 设置里没有、或者写得不像 provider/model 的一律不动文件：宁可保持现状，
        # 也不要把一个跑不通的模型写进产线。
        if want and "/" in want and want != current.get(channel):
            args += ["--set", f"{channel}={want}"]
    if not args:
        return
    try:
        proc = subprocess.run(["node", str(MODELS_TOOL), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"模型同步失败：{exc}")
        return
    if proc.returncode:
        log(f"模型同步失败（退出码 {proc.returncode}）：{(proc.stderr or proc.stdout).strip()[:300]}")
    else:
        log("模型已按网页上的设置更新：" + "、".join(a for a in args if a != "--set"))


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
    refresh_tutorial_library()
    sync_models()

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
