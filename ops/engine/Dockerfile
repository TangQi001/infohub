# CreateHub 出片引擎（compose 的 engine / maker 两个服务，profile "engine"，2026-10-10）。
#
#   engine  beatreel 本体（node bin/beatreel.mjs serve）：写分镜、生图、配音、渲染
#   maker   出片助手：每两分钟领一条任务交给 engine（ops/create_runner.py），外加工作台助手（ops/ops_runner.py）
#
# 两个服务用同一个镜像：Python（两个助手只用标准库）+ Node 22（beatreel）+ ffmpeg + Chromium（beatreel 的文字动画层）。
# beatreel 的源码由 ops/engine/fetch-beatreel.sh 放到 engine-src/beatreel（git clone 或从本地目录拷），再 COPY 进来——
# 不在构建里 git clone，私有仓库、构建机连不上 GitHub 都能构建。
#
# 构建上下文是仓库根目录：docker compose --profile engine build（scripts/install.sh --engine 会替你做）。
ARG BASE=python:3.12-slim
FROM ${BASE}

ENV PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    BEATREEL_CHROME=/usr/bin/chromium

ARG APT_MIRROR=mirrors.aliyun.com
RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|deb.debian.org|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list 2>/dev/null || true; \
    fi \
    && apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg chromium fonts-noto-cjk fonts-noto-color-emoji curl xz-utils ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

# Node 从镜像站拿官方二进制包（不靠 Docker Hub 的 node 镜像，国内构建也能过）。beatreel 要 >= 22.12。
ARG NODE_VERSION=24.18.0
ARG NODE_MIRROR=https://npmmirror.com/mirrors/node
RUN curl -fsSL "$NODE_MIRROR/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz" \
        | tar -xJ -C /usr/local --strip-components=1 --exclude CHANGELOG.md --exclude LICENSE --exclude README.md \
    && node --version

COPY engine-src/beatreel /opt/beatreel
ARG NPM_REGISTRY=https://registry.npmmirror.com
RUN cd /opt/beatreel && if [ -f package-lock.json ]; then npm ci --omit=dev --registry="$NPM_REGISTRY"; fi \
    && node bin/beatreel.mjs --version

COPY backend/app/__init__.py /srv/infohub/backend/app/__init__.py
COPY backend/app/run_history.py /srv/infohub/backend/app/run_history.py
COPY ops /srv/infohub/ops
COPY pipeline /srv/infohub/pipeline
RUN python3 /srv/infohub/ops/engine/patch-runtime.py /opt/beatreel
WORKDIR /srv/infohub
CMD ["python3", "ops/engine/maker.py"]
