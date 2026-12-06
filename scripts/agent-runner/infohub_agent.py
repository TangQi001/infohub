#!/usr/bin/env python3
"""InfoHub 外部 Agent 执行器：用你自己电脑上的 Codex / Claude Code 完成 InfoHub 的 AI 任务。

InfoHub 只通过 HTTP 发任务、收结果。这个脚本在你的机器上长轮询领任务，调本机 CLI，把答案交回去。
CLI 的登录、套餐和额度都留在你自己的机器上，InfoHub 碰不到。

    # 1. InfoHub 网页：设置 → AI 供应商 → 外部 Agent → 生成执行器令牌（权限 ai_worker）
    # 2. 本机：
    export INFOHUB_URL=https://your-infohub.example.com
    export INFOHUB_AGENT_TOKEN=ih_api_...
    python3 infohub_agent.py --kinds codex,claude

也可以把这两行写进 ~/.config/infohub/agent.env（KEY=VALUE 每行一个）。只用 Python 标准库。

English: a stdlib-only worker that long-polls InfoHub for AI jobs, runs them with your local
`codex` or `claude` CLI and posts the answers back. See README.md in this folder.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENV_FILE = Path.home() / ".config" / "infohub" / "agent.env"
UA = "InfoHubAgentRunner/1.0"
stop = threading.Event()


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class Client:
    def __init__(self, server: str, token: str):
        self.base = server.rstrip("/")
        self.token = token

    def call(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None,
             timeout: float = 30) -> tuple[int, dict | None]:
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "User-Agent": UA,
            **({"Content-Type": "application/json"} if data else {}),
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read() or b"{}")
            except ValueError:
                detail = None
            return exc.code, detail


# ------------------------------------------------------------------ 本机 CLI
def full_prompt(job: dict) -> str:
    parts = []
    if job.get("instructions"):
        parts.append(job["instructions"].strip())
    parts.append(job.get("prompt") or "")
    if job.get("output_schema") and "JSON" not in (job.get("instructions") or ""):
        parts.append("只输出一个符合下面 JSON Schema 的 JSON 对象，前后不要任何文字或代码块：\n"
                     + json.dumps(job["output_schema"], ensure_ascii=False))
    return "\n\n".join(p for p in parts if p)


def run_codex(job: dict, args, timeout: float) -> str:
    prompt = full_prompt(job)
    with tempfile.TemporaryDirectory(prefix="infohub-job-") as tmp:
        out = Path(tmp) / "answer.txt"
        cmd = [args.codex_bin, "--ask-for-approval", "never", "exec", "--ephemeral", "--skip-git-repo-check",
               "--sandbox", "read-only", "--cd", tmp, "--output-last-message", str(out)]
        if args.codex_model:
            cmd += ["--model", args.codex_model]
        cmd.append("-")
        proc = subprocess.run(cmd, input=prompt, text=True, capture_output=True, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(f"codex 退出码 {proc.returncode}：{(proc.stderr or proc.stdout)[-800:]}")
        return out.read_text(encoding="utf-8").strip() if out.exists() else proc.stdout.strip()


def run_claude(job: dict, args, timeout: float) -> str:
    # 纯文本问答：任务的 instructions 换掉 Claude Code 默认的编程助手系统提示；不给工具、不读设置、不留会话。
    system = (job.get("instructions") or "").strip() or "你是一个认真完成文字任务的助手。"
    prompt = full_prompt({**job, "instructions": ""}) if not job.get("instructions") else (job.get("prompt") or "")
    if job.get("output_schema") and "JSON" not in system:
        prompt = full_prompt({**job, "instructions": ""})
    cmd = [args.claude_bin, "-p", "--output-format", "json", "--tools", "", "--no-session-persistence",
           "--setting-sources", "", "--system-prompt", system]
    if args.claude_model:
        cmd += ["--model", args.claude_model]
    with tempfile.TemporaryDirectory(prefix="infohub-job-") as tmp:
        proc = subprocess.run(cmd, input=prompt, text=True, capture_output=True, timeout=timeout, cwd=tmp)
    if proc.returncode != 0:
        raise RuntimeError(f"claude 退出码 {proc.returncode}：{(proc.stderr or proc.stdout)[-800:]}")
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return proc.stdout.strip()
    if data.get("is_error"):
        raise RuntimeError(f"claude 报错：{str(data.get('result'))[:800]}")
    return str(data.get("result") or "").strip()


RUNNERS = {"codex": run_codex, "claude": run_claude}


def pick(kind: str, kinds: list[str]) -> str:
    if kind in RUNNERS and kind in kinds:
        return kind
    return kinds[0]


# ------------------------------------------------------------------ 主循环
def work(client: Client, job: dict, args, kinds: list[str]) -> None:
    jid = job["id"]
    cli = pick(job.get("kind") or "any", kinds)
    log(f"任务 #{jid}（{job.get('purpose')}）→ {cli}")
    lease_every = max(30, int(job.get("lease_seconds") or 600) // 3)
    done = threading.Event()

    def renew():
        while not done.wait(lease_every):
            client.call("POST", f"/api/ai/jobs/{jid}/lease")
    threading.Thread(target=renew, daemon=True).start()
    started = time.monotonic()
    try:
        answer = RUNNERS[cli](job, args, args.timeout)
        if not answer:
            raise RuntimeError(f"{cli} 没有输出")
        status, detail = client.call("POST", f"/api/ai/jobs/{jid}/result", body={"text": answer})
        log(f"任务 #{jid} 完成，用时 {time.monotonic() - started:.0f}s" if status == 200
            else f"任务 #{jid} 交回失败：{status} {detail}")
    except Exception as exc:  # noqa: BLE001 - 任何失败都要报回去，让 InfoHub 那边别傻等
        log(f"任务 #{jid} 失败：{exc}")
        client.call("POST", f"/api/ai/jobs/{jid}/fail", body={"error": str(exc)[:3900]})
    finally:
        done.set()


def main() -> int:
    load_env_file(ENV_FILE)
    ap = argparse.ArgumentParser(description="InfoHub 外部 Agent 执行器（Codex / Claude Code）")
    ap.add_argument("--server", default=os.environ.get("INFOHUB_URL", ""), help="InfoHub 地址，或环境变量 INFOHUB_URL")
    ap.add_argument("--token", default=os.environ.get("INFOHUB_AGENT_TOKEN", ""), help="ai_worker 令牌，或环境变量 INFOHUB_AGENT_TOKEN")
    ap.add_argument("--kinds", default=os.environ.get("INFOHUB_AGENT_KINDS", ""),
                    help="用哪些 CLI，逗号分隔：codex,claude（默认：本机装了哪个用哪个）")
    ap.add_argument("--name", default=os.environ.get("INFOHUB_AGENT_NAME", platform.node() or "runner"), help="这台执行器的名字")
    ap.add_argument("--concurrency", type=int, default=int(os.environ.get("INFOHUB_AGENT_CONCURRENCY", "1")))
    ap.add_argument("--timeout", type=float, default=900, help="单个任务最长秒数")
    ap.add_argument("--codex-bin", default=os.environ.get("INFOHUB_CODEX_BIN", "codex"))
    ap.add_argument("--codex-model", default=os.environ.get("INFOHUB_CODEX_MODEL", ""))
    ap.add_argument("--claude-bin", default=os.environ.get("INFOHUB_CLAUDE_BIN", "claude"))
    ap.add_argument("--claude-model", default=os.environ.get("INFOHUB_CLAUDE_MODEL", ""))
    ap.add_argument("--once", action="store_true", help="做完一个任务（或等一轮没有）就退出，测试用")
    args = ap.parse_args()
    if not args.server or not args.token:
        ap.error("需要 --server 和 --token（或 INFOHUB_URL / INFOHUB_AGENT_TOKEN，或写进 ~/.config/infohub/agent.env）")

    wanted = [k.strip() for k in args.kinds.split(",") if k.strip()] or list(RUNNERS)
    kinds = [k for k in wanted if k in RUNNERS and shutil.which(getattr(args, f"{k}_bin"))]
    if not kinds:
        ap.error(f"本机找不到 {' / '.join(wanted)}：先装好并登录 Codex CLI 或 Claude Code")
    client = Client(args.server, args.token)
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    log(f"执行器 {args.name} 已启动：{', '.join(kinds)} → {client.base}")

    slots = threading.Semaphore(max(1, args.concurrency))
    backoff = 5
    while not stop.is_set():
        slots.acquire()
        try:
            status, job = client.call("GET", "/api/ai/jobs/next", timeout=70, params={
                "wait": 25, "kinds": ",".join(kinds), "runner": args.name})
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            slots.release()
            log(f"连不上 InfoHub：{exc}，{backoff}s 后重试")
            stop.wait(backoff)
            backoff = min(backoff * 2, 300)
            continue
        backoff = 5
        if status == 204 or not job:
            slots.release()
            if args.once:
                return 0
            continue
        if status != 200:
            slots.release()
            log(f"领任务失败：{status} {job}")
            if status in (401, 403):
                return 2
            stop.wait(30)
            continue

        def run(j=job):
            try:
                work(client, j, args, kinds)
            finally:
                slots.release()
        if args.once:
            run()
            return 0
        threading.Thread(target=run, daemon=True).start()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
