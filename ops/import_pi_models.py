#!/usr/bin/env python3
"""把 pi 的模型供应商（~/.pi/agent/models.json）导进 InfoHub 的「AI 供应商」（M4，2026-10-09）。

一次性的搬家工具：导完以后供应商、key 都在网页「设置 → AI 供应商」里管，pi 可以卸了。
重复跑是安全的：同名供应商只更新地址、key 和模型列表，不动网页上改过的开关。

    INFOHUB_AUTH_TOKEN=... python3 ops/import_pi_models.py [--file ~/.pi/agent/models.json]

只用标准库，和别的 runner 一样。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--file", default=str(Path.home() / ".pi/agent/models.json"))
    ap.add_argument("--api", default=os.environ.get("INFOHUB_API", "http://127.0.0.1:8100/api"))
    args = ap.parse_args()

    token = os.environ.get("INFOHUB_AUTH_TOKEN", "").strip()
    if not token:
        print("× 没有 INFOHUB_AUTH_TOKEN（在 ~/.config/infohub/runner.env 里）", file=sys.stderr)
        return 2
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    req = urllib.request.Request(
        f"{args.api.rstrip('/')}/ai/providers/import-pi",
        data=json.dumps(data).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            out = json.loads(res.read().decode())
    except urllib.error.HTTPError as exc:
        print(f"× HTTP {exc.code}：{exc.read().decode()[:400]}", file=sys.stderr)
        return 1
    for k, label in (("created", "新建"), ("updated", "更新"), ("skipped", "跳过")):
        if out.get(k):
            print(f"{label}：{'、'.join(out[k])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
