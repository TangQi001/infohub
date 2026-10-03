# MediaCrawler as a sidecar for InfoHub's domestic-platform collector.
#
# Not vendored into this repo: MediaCrawler is a large upstream project with its
# own licence and release cadence, and pinning a clone is honest about that
# while still being reproducible.
#
# Its own API service (api/main.py) is the interface -- see
# backend/app/collectors/mediacrawler.py, which speaks to it directly rather
# than through a wrapper written here.
FROM python:3.11-slim

# The server's direct GitHub access is unreliable (measured: GnuTLS resets
# mid-clone), so both the source and a proxy are build arguments. The gitee
# mirror is the fallback that needs no proxy:
#   --build-arg MC_REPO=https://gitee.com/nanmicoder/MediaCrawler.git
ARG MC_REPO=https://github.com/NanmiCoder/MediaCrawler.git
ARG MC_REF=main
ARG HTTP_PROXY=
ARG HTTPS_PROXY=

ENV PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=300 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

# deb.debian.org is unreachable from this server's build containers (measured:
# connection timed out). Same mirror switch as backend/Dockerfile.
ARG APT_MIRROR=mirrors.aliyun.com
RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|deb.debian.org|$APT_MIRROR|g" \
            /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list 2>/dev/null || true; \
    fi

RUN apt-get update && apt-get install -y --no-install-recommends \
        git ca-certificates curl nodejs \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv==0.5.11

WORKDIR /srv
RUN http_proxy=$HTTP_PROXY https_proxy=$HTTPS_PROXY \
    git clone --depth 1 --branch $MC_REF $MC_REPO mediacrawler

WORKDIR /srv/mediacrawler

# The API service shells out to `uv run python main.py`, so the environment it
# resolves has to be the one built here -- not a fresh one created at first
# request, which would download the whole dependency set while a collector pass
# is waiting on it.
# uv.lock pins pypi.tuna.tsinghua.edu.cn (a domestic mirror): through the egress proxy
# its TLS handshake fails (measured 09-26), so this step goes direct.
RUN env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy uv sync

# --with-deps pulls the system libraries Chromium needs; without it the browser
# is present and fails to launch, which surfaces as a crawl that starts and
# immediately errors.
# System libraries come from the apt mirror directly: apt ignores NO_PROXY, and the
# egress proxy returns 502 for the domestic mirror. The browser itself needs the proxy.
RUN env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy \
    uv run playwright install-deps chromium
RUN http_proxy=$HTTP_PROXY https_proxy=$HTTPS_PROXY \
    uv run playwright install chromium

# Both are bind-mounted in compose. browser_data holds the per-platform logged-in
# Chromium profiles (config.USER_DATA_DIR = "%s_user_data_dir"), which is the
# whole reason this container is stateful: lose it and every platform needs
# logging into again.
RUN mkdir -p /srv/mediacrawler/data /srv/mediacrawler/browser_data
VOLUME ["/srv/mediacrawler/data", "/srv/mediacrawler/browser_data"]

EXPOSE 8080
CMD ["uv", "run", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8080"]
