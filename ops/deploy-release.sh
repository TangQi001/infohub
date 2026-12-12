#!/usr/bin/env bash
# 把一个 Release 标签部署到这台机器的 infohub（GitHub Actions 自托管 runner 在 release.yml 末尾调用）。
#
#   bash ops/deploy-release.sh v1.0.1        在该标签的检出目录里执行
#
# 做法照 memory 里「手动部署」那套：
#   * 先给 api / worker / web / browser 的当前镜像打 before-<标签> 回滚标签；
#   * web：宿主机 vite 构建进 build-dist，再 compose build web（容器里 npm 会崩）；
#   * api / worker / browser：requirements 没变就在现有镜像上叠一层 app 代码（宿主机 apt 构建不通），
#     变了就走完整 compose build；
#   * 重启后查 /api/health，不通就把四个服务回滚到 before-<标签>。
# .env 和 docker-compose.override.yml 不进仓库，从正在运行的那份目录（环境变量 INFOHUB_LIVE_DIR，写在 runner 的 systemd 单元里）拷进检出目录，
# 结束后删掉。数据卷、端口都和现在一致（compose 项目名固定为 infohub）。
set -Eeuo pipefail

tag=${1:?用法: deploy-release.sh <标签>}
live=${INFOHUB_LIVE_DIR:?需要环境变量 INFOHUB_LIVE_DIR，指向正在运行的 infohub 目录（放 .env 和 docker-compose.override.yml）}
here=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
services=(api worker web browser)
health_url=${INFOHUB_HEALTH_URL:-http://127.0.0.1:8100/api/health}

cd "$here"
[ -f "$live/.env" ] && [ -f "$live/docker-compose.override.yml" ] || { echo "找不到 $live 下的 .env / docker-compose.override.yml" >&2; exit 1; }
cp "$live/.env" .env
cp "$live/docker-compose.override.yml" docker-compose.override.yml
chmod 600 .env
trap 'rm -f "$here/.env" "$here/docker-compose.override.yml"' EXIT

store=$(sed -n 's/^INFOHUB_STORE=//p' .env | head -1)
state="${store:?.env 里没有 INFOHUB_STORE}/deploy-release.state"
dc() { docker compose "$@"; }

hash_of() { sha256sum "$1" | cut -d' ' -f1; }
want_req=$(hash_of backend/requirements.txt)
want_req_browser=$(hash_of backend/requirements-browser.txt)
if [ -f "$state" ]; then
  have_req=$(sed -n 's/^requirements=//p' "$state")
  have_req_browser=$(sed -n 's/^requirements_browser=//p' "$state")
else  # 第一次：和现在正在跑的那份源码比
  have_req=$(hash_of "$live/backend/requirements.txt")
  have_req_browser=$(hash_of "$live/backend/requirements-browser.txt")
fi

echo "== 部署 $tag：先打回滚标签 before-$tag"
for s in "${services[@]}"; do docker tag "infohub-$s:latest" "infohub-$s:before-$tag"; done

start_all() {
  dc up -d --no-deps "${services[@]}" || echo "(compose up 报错，按容器实际状态继续)"
  for s in "${services[@]}"; do
    c="infohub-$s-1"
    if [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null || true)" != true ]; then
      echo "$c 没在运行，docker start"; docker start "$c" >/dev/null || true
    fi
  done
}

rollback() {
  trap - ERR
  echo "!! 部署失败，回滚到 before-$tag" >&2
  for s in "${services[@]}"; do docker tag "infohub-$s:before-$tag" "infohub-$s:latest"; done
  start_all || true
}
trap 'rollback; rm -f "$here/.env" "$here/docker-compose.override.yml"' ERR

echo "== 构建 web"
( cd web && npm ci --no-audit --no-fund && npx vite build --outDir build-dist --emptyOutDir )
dc build web

layer() {  # layer <服务> <镜像名>：在现有镜像上叠 app 代码
  local tmp; tmp=$(mktemp -d)
  printf 'FROM %s:latest\nCOPY app ./app\n' "$2" > "$tmp/Dockerfile"
  docker build -f "$tmp/Dockerfile" -t "$2:latest" backend
  rm -rf "$tmp"
}
if [ "$want_req" = "$have_req" ]; then
  echo "== requirements.txt 没变：api / worker 叠代码层"
  layer api infohub-api; layer worker infohub-worker
else
  echo "== requirements.txt 变了：完整构建 api / worker"
  dc build api worker
fi
if [ "$want_req" = "$have_req" ] && [ "$want_req_browser" = "$have_req_browser" ]; then
  layer browser infohub-browser
else
  echo "== browser 依赖变了：完整构建 browser"
  dc build browser
fi

echo "== 重启 ${services[*]}"
# docker 里可能残留删不掉的“幽灵”容器（docker ps -a 列得出、inspect 查不到），compose 每次都会去重建它，
# 报 "No such container" 并退出非 0，于是 web（依赖 api）停在 Created。只有重启 docker 守护进程才能清掉。
# 所以 compose 的退出码不作数：跑完后把没起来的容器直接 docker start，再以健康检查为准。
start_all

echo "== 健康检查 $health_url"
ok=
for _ in $(seq 1 40); do
  if curl -fsS --max-time 5 "$health_url" >/dev/null 2>&1; then ok=1; break; fi
  sleep 3
done
[ -n "$ok" ] || false

trap - ERR
printf 'tag=%s\nrequirements=%s\nrequirements_browser=%s\ndeployed_at=%s\n' \
  "$tag" "$want_req" "$want_req_browser" "$(date -Is)" > "$state"
echo "== $tag 部署完成"
