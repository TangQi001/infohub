#!/usr/bin/env bash
# 构建 InfoHub 前端并准备镜像上下文。
#
# 两个环境坑，脚本已经把绕法都固化进去：
#   1. Node 20 镜像自带的 npm 11/12 装依赖必崩（Exit handler never called!）。
#      Node 22 + npm 10 正常。所以固定用 node:22-alpine。
#   2. alpine 装的 rollup 原生二进制在 glibc 宿主机上跑不起来
#      （MODULE_NOT_FOUND）。所以构建必须在容器里做，不能在宿主机跑 vite。
#
# .dockerignore 排除了 dist，所以复制成 build-dist 给 Dockerfile.prebuilt 用。
set -euo pipefail
cd "$(dirname "$0")"

docker run --rm -v "$PWD":/w -w /w node:22-alpine sh -c '
  set -e
  [ -d node_modules/.bin ] || npm install --no-audit --no-fund --loglevel=error
  ./node_modules/.bin/tsc -b
  ./node_modules/.bin/vite build
'

rm -rf build-dist
cp -r dist build-dist
echo "已准备 build-dist。接着跑： cd .. && docker compose build web && docker compose up -d web"
