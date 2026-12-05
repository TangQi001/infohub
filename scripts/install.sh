#!/usr/bin/env bash
# CreateHub（InfoHub）一键部署（2026-10-10）。在一台装了 Docker（含 compose v2）的 Linux 机器上：
#
#   git clone <这个仓库> createhub && cd createhub
#   bash scripts/install.sh                 # 阅读器、采集、AI 处理、稿件台
#   bash scripts/install.sh --browser       # 再加上浏览器容器：扫码登录、发布到各平台（compose profile "browser"）
# oss:private-begin
#   bash scripts/install.sh --engine        # 再加上出片引擎 beatreel（拉源码、构建，要几分钟）
# oss:private-end
#
# 做的事：没有 .env 就从 .env.example 生成，并把数据库密码、接口口令、登录态加密钥匙、管理员密码
# 这些随机生成好（已经填了的不动）；建资产目录；docker compose up -d --build；等网页起来，打印地址。
# 再跑一次是安全的：只补没填的，不改已有的。
#
# 选项（环境变量）：
#   INFOHUB_STORE=/srv/createhub-data   资产目录（数据库、上传、成片、登录态）。默认仓库里的 ./store
#   INFOHUB_PORT=8099                   网页端口
#   INFOHUB_APT_MIRROR / INFOHUB_PIP_INDEX_URL / INFOHUB_NPM_REGISTRY   构建用的国内镜像（写进 .env，见 README）
# oss:private-begin
#   BEATREEL_SRC=/path/to/beatreel      --engine 时从本地目录拿 beatreel 源码；不给就 git clone（BEATREEL_REPO / BEATREEL_REF）
# oss:private-end
set -euo pipefail
cd "$(dirname "$0")/.."

ENGINE=0
BROWSER=0
for a in "$@"; do
  case "$a" in
    --browser) BROWSER=1 ;;
    # oss:private-begin
    --engine) ENGINE=1 ;;
    # oss:private-end
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "不认识的参数：$a" >&2; exit 2 ;;
  esac
done

say() { printf '\n== %s\n' "$*"; }
need() { command -v "$1" >/dev/null 2>&1 || { echo "× 没装 $1：$2" >&2; exit 1; }; }
need docker "先装 Docker：https://docs.docker.com/engine/install/"
docker compose version >/dev/null 2>&1 || { echo "× docker compose（v2）不可用：装 docker-compose-plugin" >&2; exit 1; }
rand() { head -c 48 /dev/urandom | od -An -tx1 | tr -d ' \n' | cut -c1-"$1"; }

# ---------------------------------------------------------------- .env
say "配置（.env）"
[ -f .env ] || { cp .env.example .env; chmod 600 .env; echo "从 .env.example 生成了 .env"; }
setkey() {  # setkey KEY VALUE：只在 KEY 没填（或还是示例里的 change-me）时写
  local k="$1" v="$2" cur
  cur="$(grep -E "^$k=" .env | tail -1 | cut -d= -f2- || true)"
  if [ -z "$cur" ] || [ "$cur" = "change-me" ]; then
    if grep -qE "^$k=" .env; then
      # 值里只有十六进制 / 路径字符，sed 分隔符用 |
      sed -i "s|^$k=.*|$k=$v|" .env
    else
      echo "$k=$v" >> .env
    fi
    echo "  $k 已生成"
  fi
}
setkey POSTGRES_PASSWORD "$(rand 32)"
setkey INFOHUB_AUTH_TOKEN "$(rand 48)"
VAULT_STORE="$(grep -E '^INFOHUB_STORE=' .env | tail -1 | cut -d= -f2-)"
VAULT_STORE="${INFOHUB_STORE:-${VAULT_STORE:-./store}}"
[ -f "$VAULT_STORE/app/secret.key" ] || setkey INFOHUB_SECRET_KEY "$(rand 64)"
setkey INFOHUB_ADMIN_PASSWORD "$(rand 16)"
# oss:private-begin
setkey BEATREEL_API_TOKEN "$(rand 40)"
# oss:private-end
# --browser：把 browser 写进 COMPOSE_PROFILES，以后手动 docker compose up 也会带上它。
if [ "$BROWSER" = 1 ]; then
  profiles="$(grep -E '^COMPOSE_PROFILES=' .env | tail -1 | cut -d= -f2- || true)"
  case ",$profiles," in
    *,browser,*) ;;
    *) profiles="${profiles:+$profiles,}browser"
       if grep -qE '^COMPOSE_PROFILES=' .env; then sed -i "s|^COMPOSE_PROFILES=.*|COMPOSE_PROFILES=$profiles|" .env
       else echo "COMPOSE_PROFILES=$profiles" >> .env; fi
       echo "  COMPOSE_PROFILES=$profiles" ;;
  esac
fi
[ -n "${INFOHUB_STORE:-}" ] && sed -i "s|^INFOHUB_STORE=.*|INFOHUB_STORE=$INFOHUB_STORE|" .env
[ -n "${INFOHUB_PORT:-}" ] && sed -i "s|^INFOHUB_PORT=.*|INFOHUB_PORT=$INFOHUB_PORT|" .env
STORE="$(grep -E '^INFOHUB_STORE=' .env | tail -1 | cut -d= -f2-)"; STORE="${STORE:-./store}"
PORT="$(grep -E '^INFOHUB_PORT=' .env | tail -1 | cut -d= -f2-)"; PORT="${PORT:-8099}"

# ---------------------------------------------------------------- 资产目录
say "资产目录 $STORE"
mkdir -p "$STORE"/{postgres,app,createhub,library,uploads,apk} "$STORE"/extra/{ms-playwright,sau-cookies,xhs-mcp}
PROFILE=()
# oss:private-begin
mkdir -p "$STORE"/{factory,beatreel} "$STORE"/extra/wb-docs
# compose 会把 beatreel 的 key 文件挂进容器；文件不存在 Docker 会建成目录，所以先放一个空的。
[ -f "$STORE/extra/beatreel-keys.env" ] || { printf '# beatreel 用的模型 key，一行一个，例如 DASHSCOPE_API_KEY=sk-...\n' > "$STORE/extra/beatreel-keys.env"; chmod 600 "$STORE/extra/beatreel-keys.env"; }

# ---------------------------------------------------------------- 出片引擎
if [ "$ENGINE" = 1 ]; then
  say "出片引擎（beatreel）源码"
  bash ops/engine/fetch-beatreel.sh
  PROFILE=(--profile engine)
fi
# oss:private-end

# ---------------------------------------------------------------- 起
say "构建并启动（第一次要几分钟）"
docker compose "${PROFILE[@]}" up -d --build

say "等网页起来"
for i in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then ok=1; break; fi
  sleep 3
done
[ "${ok:-0}" = 1 ] || { echo "× 3 分钟还没起来：docker compose logs api" >&2; exit 1; }

ADMIN="$(grep -E '^INFOHUB_ADMIN_USER=' .env | cut -d= -f2-)"
cat <<EOF

✓ 起来了：http://<这台机器的地址>:$PORT
  管理员：${ADMIN:-admin}，密码在 .env 的 INFOHUB_ADMIN_PASSWORD（登录后在右上角改掉）
  注册：默认关闭（只有管理员能建号），在 设置 → 注册与会员 里可以改成开放或邀请制
  资产目录：$STORE（备份它，连同 app/secret.key——丢了那把钥匙，平台账号都要重新扫码）

接下来在网页上：
  1. 设置 → AI 供应商：填一家 OpenAI 兼容的模型网关和 key（日报、摘要、写稿都靠它）
  2. 设置 → 发布 → 自媒体账号：加平台账号、扫码登录（要 --browser）
  3. 设置 → 平台 → 模块：看每个模块是不是都在跑
EOF
# oss:private-begin
[ "$ENGINE" = 1 ] && echo "  4. beatreel 的模型 key 写进 $STORE/extra/beatreel-keys.env，然后 docker compose --profile engine restart engine maker"
# oss:private-end
exit 0
