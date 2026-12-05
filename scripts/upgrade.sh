#!/usr/bin/env bash
# Build checked-out code; retain .env, vault keys and assets.
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose config --quiet
docker compose build
docker compose up -d --no-build
echo "Upgrade completed. Check docker compose ps and the module status page."
