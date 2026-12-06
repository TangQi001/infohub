#!/usr/bin/env bash
# 把 beatreel 的源码放到 engine-src/beatreel，给 ops/engine/Dockerfile 用。
#
#   BEATREEL_SRC=/path/to/beatreel  bash ops/engine/fetch-beatreel.sh   从本地目录拷（不带 .git、node_modules）
#   BEATREEL_REPO=https://github.com/<owner>/beatreel.git bash ops/engine/fetch-beatreel.sh   git clone
#
# 私有仓库在地址里带令牌：https://<token>@github.com/<owner>/beatreel.git。BEATREEL_REF 选分支或 tag（默认 main）。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DEST="$ROOT/engine-src/beatreel"
REPO="${BEATREEL_REPO:-}"
REF="${BEATREEL_REF:-main}"

rm -rf "$DEST"
mkdir -p "$ROOT/engine-src"
if [ -n "${BEATREEL_SRC:-}" ]; then
  [ -f "$BEATREEL_SRC/bin/beatreel.mjs" ] || { echo "× $BEATREEL_SRC 不像 beatreel 的源码目录（没有 bin/beatreel.mjs）" >&2; exit 1; }
  mkdir -p "$DEST"
  tar -C "$BEATREEL_SRC" --exclude=.git --exclude=node_modules --exclude='.env*' --exclude=keys.env --exclude='*.session*' -cf - . | tar -C "$DEST" -xf -
  echo "✓ beatreel 从 $BEATREEL_SRC 拷到了 $DEST"
else
  [ -n "$REPO" ] || { echo "× 要 BEATREEL_SRC（本地源码目录）或 BEATREEL_REPO（git 地址）" >&2; exit 1; }
  git clone --depth 1 -b "$REF" "$REPO" "$DEST"
  rm -rf "$DEST/.git"
  echo "✓ beatreel $REF 克隆到了 $DEST"
fi
