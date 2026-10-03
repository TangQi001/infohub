FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# WeasyPrint renders the daily report PDF through Pango and Cairo, which are
# system libraries rather than wheels -- without them the import fails at
# runtime, not at build time. fonts-noto-cjk is what makes the PDF legible: with
# no CJK face installed the text still lays out, it just renders as boxes.
# tzdata is what makes "a day" mean a Beijing day rather than a UTC one.
# Measured from this host: deb.debian.org serves at ~120 KB/s and mirrors.aliyun
# at ~510 KB/s, which is the difference between a two-minute step and a
# ten-minute one for the 57 MB CJK font package below. Overridable so the image
# still builds outside China, where the default is the faster one.
ARG APT_MIRROR=mirrors.aliyun.com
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
# Same story for PyPI: ~90 KB/s from this host, which made the pip step take ten
# minutes whenever requirements.txt changed. ARGs are visible to RUN as env vars,
# and pip reads PIP_INDEX_URL; pass an empty value to use pypi.org.
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Collector state (Telegram sessions) lives here; mounted as a volume.
RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
