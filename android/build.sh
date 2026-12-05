#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# 缓存、签名和 APK 都放在资产目录（和 docker-compose 的 INFOHUB_STORE 同一个），默认仓库里的 ./store。
store_default="$project_dir/../store"
# oss:private-begin
store_default="$HOME/Project/Store/infohub"
# oss:private-end
store=${INFOHUB_STORE:-$store_default}
image=maven:3.9-eclipse-temurin-17
cache="$store/android-build-cache"
signing="$store/android-keystore"
output="$store/apk"

mkdir -p "$cache" "$output"
mkdir -m 700 -p "$signing"

# 下载 SDK / Gradle 要代理时：--proxy（默认宿主机 7890 端口），或 INFOHUB_BUILD_PROXY=http://host.docker.internal:端口。
proxy_args=()
proxy=${INFOHUB_BUILD_PROXY:-}
if [[ ${1:-} == --proxy && $# == 1 ]]; then
    proxy=${proxy:-http://host.docker.internal:7890}
elif (( $# != 0 )); then
    printf 'Usage: %s [--proxy]\n' "$0" >&2
    exit 2
fi
if [[ -n $proxy ]]; then
    proxy_args=(
        --add-host host.docker.internal:host-gateway
        --env "HTTP_PROXY=$proxy" --env "HTTPS_PROXY=$proxy"
        --env "http_proxy=$proxy" --env "https_proxy=$proxy"
        --env INFOHUB_BUILD_PROXY=1
    )
fi

docker run --rm --entrypoint bash "${proxy_args[@]}" \
    --user "$(id -u):$(id -g)" \
    --env HOME=/cache/home \
    --env GRADLE_USER_HOME=/cache/gradle \
    --env ANDROID_HOME=/cache/sdk \
    --env INFOHUB_SIGNING_PROPERTIES=/signing/keystore.properties \
    --env "INFOHUB_SERVER_URL=${INFOHUB_SERVER_URL:-}" \
    --mount "type=bind,src=$project_dir,dst=/project" \
    --mount "type=bind,src=$cache,dst=/cache" \
    --mount "type=bind,src=$signing,dst=/signing" \
    --mount "type=bind,src=$output,dst=/output" \
    --workdir /project \
    "$image" /project/build-in-container.sh
