#!/usr/bin/env python3
"""Container supervisor: operations and rendering remain independently responsive."""
from __future__ import annotations
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
STORE = Path(os.environ.get("INFOHUB_STORE", "/store"))
PAUSED = STORE / "createhub" / "_status" / "create.paused"
EVERY = max(1, int(os.environ.get("INFOHUB_CREATE_EVERY", "120")))
_stop = False

def log(msg):
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [maker] {msg}", flush=True)

def on_signal(signum, frame):
    global _stop
    _stop = True

def terminate(proc):
    if proc is None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()

def main():
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    sys.path.insert(0, str(HERE.parent / 'backend'))
    from app.run_history import runtime_env
    env = {**os.environ, "INFOHUB_RUNNER_MODE": "container"}
    ops = render = None
    next_ops = 0.0
    next_create = time.monotonic() + max(0, int(os.environ.get("INFOHUB_CREATE_START_DELAY", "30")))
    try:
        while not _stop:
            now = time.monotonic()
            if ops is not None and ops.poll() is not None:
                log(f"ops exited {ops.returncode}; retrying in 10s")
                ops = None
                next_ops = now + 10
            if ops is None and now >= next_ops:
                ops = subprocess.Popen([sys.executable, str(HERE / "ops_runner.py")],
                                       env=env, start_new_session=True)
            if render is not None and render.poll() is not None:
                log(f"render batch exited {render.returncode}")
                render = None
                next_create = now + EVERY
            if render is None and now >= next_create:
                next_create = now + EVERY
                if not PAUSED.exists():
                    render = subprocess.Popen([sys.executable, str(HERE / "create_runner.py")],
                                              env={**env, **runtime_env("infohub-create")}, start_new_session=True)
            time.sleep(1)
    finally:
        terminate(render)
        terminate(ops)
    return 0

if __name__ == "__main__":
    sys.exit(main())
