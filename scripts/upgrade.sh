#!/usr/bin/env bash
# Build checked-out code; retain .env, vault keys and assets.
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose config --quiet
# oss:private-begin
if docker compose config --services | grep -qx engine; then
  [ -d engine-src/beatreel ] || bash ops/engine/fetch-beatreel.sh
fi
# oss:private-end
docker compose build
docker compose up -d --no-build
echo "Upgrade completed. Check docker compose ps and the module status page."
