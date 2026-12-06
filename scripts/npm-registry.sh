#!/usr/bin/env bash
# 把 web/package-lock.json 里的 resolved 地址在 npm 镜像和官方源之间互换（不联网、不重新生成 lockfile）。
#   scripts/npm-registry.sh [lockfile] [official|npmmirror]
# 默认把 registry.npmmirror.com 换成 registry.npmjs.org（仓库里提交的是官方源；国内机器上要装依赖时可以临时换成镜像，提交前换回来）。
# 两边的包内容一样，integrity 校验值不用改。
set -euo pipefail
lock=${1:-"$(dirname "$0")/../web/package-lock.json"}
case ${2:-official} in
    official)  from='https://registry.npmmirror.com/' to='https://registry.npmjs.org/' ;;
    npmmirror) from='https://registry.npmjs.org/' to='https://registry.npmmirror.com/' ;;
    *) echo "用法：$0 [lockfile] [official|npmmirror]" >&2; exit 2 ;;
esac
before=$(grep -c "\"resolved\": \"$from" "$lock" || true)
sed -i "s|\"resolved\": \"$from|\"resolved\": \"$to|g" "$lock"
echo "$lock：替换了 $before 处 $from → $to"
