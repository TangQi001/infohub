FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# WeasyPrint renders the daily report PDF through Pango and Cairo, which are
# system libraries rather than wheels -- without them the import fails at
# runtime, not at build time. fonts-noto-cjk is what makes the PDF legible: with
# no CJK face installed the text still lays out, it just renders as boxes.
# tzdata is what makes "a day" mean a Beijing day rather than a UTC one.
# APT_MIRROR swaps deb.debian.org for a mirror host (e.g. mirrors.aliyun.com,
# much faster from mainland China for the 57 MB CJK font package below). Empty
# = the official Debian mirrors. compose passes INFOHUB_APT_MIRROR from .env.
ARG APT_MIRROR=
RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|deb.debian.org|$APT_MIRROR|g" \
            /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list 2>/dev/null || true; \
    fi

RUN apt-get update && apt-get install -y --no-install-recommends \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        libffi8 \
        shared-mime-info \
        fonts-noto-cjk \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv

COPY requirements.txt .
# Same for PyPI: PIP_INDEX_URL (e.g. https://mirrors.aliyun.com/pypi/simple/);
# empty = pypi.org. compose passes INFOHUB_PIP_INDEX_URL from .env.
ARG PIP_INDEX_URL=
RUN PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.org/simple}" pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Collector state (Telegram sessions) lives here; mounted as a volume.
RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
