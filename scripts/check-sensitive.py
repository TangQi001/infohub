#!/usr/bin/env python3
"""提交 / 推送前扫一遍仓库里会被跟踪的文件，拦住个人信息和密钥（2026-12-06 合仓后取代 oss 导出）。

通用规则写在这里（谁都能用，CI 也跑）：私钥块、常见 API key 格式、InfoHub 令牌、/home/<用户名>/ 绝对路径。
个人规则写在仓库根目录的 .sensitive.local（不进仓库）：
    [deny]            一行一条：普通文字按字面、不分大小写；re: 开头是正则
    your-name@example.com
    re:\\b203\\.0\\.113\\.\\d+\\b
    [allow]           命中后再放行：re: 完整匹配命中的那段；line: 在整行里搜到就放行；
    docs/** :: line:示例        前面加「路径glob :: 」只对匹配的文件生效

    python3 scripts/check-sensitive.py            扫 git 会跟踪的文件（含未提交的改动和新文件）
    python3 scripts/check-sensitive.py --staged   只扫暂存区（pre-commit 钩子用）
退出码 0 = 干净，1 = 有命中。
"""
from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / ".sensitive.local"

GENERIC = [
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"), "私钥"),
    (re.compile(r"\b(?:sk|rk)-[A-Za-z0-9_-]{32,}\b"), "API key"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), "GitHub 令牌"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS key"),
    (re.compile(r"\bih_api_[A-Za-z0-9_-]{43}\b"), "InfoHub 令牌"),
    (re.compile(r"/home/(?!user\b|runner\b|ubuntu\b|node\b|app\b|<)[a-z][a-z0-9_-]{1,31}/"), "/home 绝对路径"),
]
# 通用规则的放行：示例、测试里故意写的假值
GENERIC_ALLOW = [re.compile(r"ih_api_(?:x+|\.\.\.|…)"), re.compile(r"sk-(?:x+|\.\.\.|…)")]
SKIP = ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.gif", "*.ico", "*.pdf", "*.apk", "*.jar", "*.woff*", "*.ttf",
        "web/package-lock.json", "*.min.js")


def load_local():
    deny, allow, section = [], [], "deny"
    if not LOCAL.is_file():
        return deny, allow
    for raw in LOCAL.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line in ("[deny]", "[allow]"):
            section = line[1:-1]
            continue
        if section == "deny":
            rx = re.compile(line[3:], re.I) if line.startswith("re:") else re.compile(re.escape(line), re.I)
            deny.append((rx, line))
            continue
        scope = None
        if " :: " in line:
            scope, line = (s.strip() for s in line.split(" :: ", 1))
        if line.startswith("line:"):
            allow.append((scope, "line", re.compile(line[5:], re.I)))
        elif line.startswith("re:"):
            allow.append((scope, "word", re.compile(line[3:], re.I)))
        else:
            allow.append((scope, "word", re.compile(re.escape(line), re.I)))
    return deny, allow


def files(staged: bool) -> list[str]:
    if staged:
        cmd = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"]
    else:
        cmd = ["git", "ls-files", "--cached", "--others", "--exclude-standard"]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if f and not any(fnmatch.fnmatch(f, g) for g in SKIP)]


def read(rel: str, staged: bool) -> str | None:
    if staged:
        data = subprocess.run(["git", "show", f":{rel}"], cwd=ROOT, capture_output=True).stdout
    else:
        path = ROOT / rel
        if not path.is_file():
            return None
        data = path.read_bytes()
    if b"\0" in data[:8000]:
        return None
    return data.decode("utf-8", "replace")


def allowed(rel: str, line: str, word: str, allow) -> bool:
    for scope, kind, rx in allow:
        if scope is not None and not fnmatch.fnmatch(rel, scope):
            continue
        if (kind == "word" and rx.fullmatch(word)) or (kind == "line" and rx.search(line)):
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="拦住要进仓库的个人信息和密钥")
    ap.add_argument("--staged", action="store_true", help="只扫暂存区")
    args = ap.parse_args()
    deny, allow = load_local()
    rules = [(rx, label, False) for rx, label in GENERIC] + [(rx, label, True) for rx, label in deny]
    hits = []
    for rel in files(args.staged):
        text = read(rel, args.staged)
        if text is None:
            continue
        for n, line in enumerate([rel] + text.splitlines()):
            for rx, label, personal in rules:
                for m in rx.finditer(line):
                    word = m.group(0)
                    if not personal and any(a.search(word) for a in GENERIC_ALLOW):
                        continue
                    if allowed(rel, line, word, allow):
                        continue
                    hits.append(f"{rel}{'' if n == 0 else f':{n}'}: [{label if not personal else '个人'}] {line.strip()[:140]}")
    if not LOCAL.is_file():
        print("（没有 .sensitive.local：只查了通用规则）", file=sys.stderr)
    for h in hits:
        print(h)
    print(f"{'✗' if hits else '✓'} {len(hits)} 处命中", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
