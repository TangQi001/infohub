#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
store=/home/user/Project/Store/infohub
image=maven:3.9-eclipse-temurin-17
cache="$store/android-build-cache"
signing="$store/android-keystore"
output="$store/apk"

mkdir -p "$cache" "$output"
mkdir -m 700 -p "$signing"

proxy_args=()
if [[ ${1:-} == --proxy && $# == 1 ]]; then
    proxy=http://host.docker.internal:7890
    proxy_args=(
        --add-host host.docker.internal:host-gateway
        --env "HTTP_PROXY=$proxy" --env "HTTPS_PROXY=$proxy"
        --env "http_proxy=$proxy" --env "https_proxy=$proxy"
        --env INFOHUB_BUILD_PROXY=1
    )
elif (( $# != 0 )); then
    printf 'Usage: %s [--proxy]\n' "$0" >&2
    exit 2
fi

docker run --rm --entrypoint bash "${proxy_args[@]}" \
    --user "$(id -u):$(id -g)" \
    --env HOME=/cache/home \
    --env GRADLE_USER_HOME=/cache/gradle \
    --env ANDROID_HOME=/cache/sdk \
    --env INFOHUB_SIGNING_PROPERTIES=/signing/keystore.properties \
    --mount "type=bind,src=$project_dir,dst=/project" \
    --mount "type=bind,src=$cache,dst=/cache" \
    --mount "type=bind,src=$signing,dst=/signing" \
    --mount "type=bind,src=$output,dst=/output" \
    --workdir /project \
    "$image" /project/build-in-container.sh
