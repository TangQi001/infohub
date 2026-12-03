"""Store design covers at collection time. Reading a cover only uses local disk."""
from __future__ import annotations

import hashlib
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image, ImageOps

from ..collectors.base import NEUTRAL_USER_AGENT, http_client
from ..config import settings

_HOSTS = ("awwwards.com", "behance.net", "cdn.dribbble.com")
_MAX_BYTES = 8 * 1024 * 1024
_MAX_PIXELS = 24_000_000
_IMAGES = re.compile(r"<img\b[^>]*>", re.I)
_SOURCE = re.compile(r"""\ssrc\s*=\s*["']([^"']+)["']""", re.I)
_KEY = re.compile(r"[a-f0-9]{64}")
_PREFIX = "/api/design/assets/"
log = logging.getLogger(__name__)


def _allowed(url: str) -> bool:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        return (parts.scheme == "https" and parts.port in (None, 443) and parts.username is None
                and any(host == domain or host.endswith("." + domain) for domain in _HOSTS))
    except ValueError:
        return False


def key_for(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def asset_path(key: str) -> Path | None:
    if not _KEY.fullmatch(key):
        return None
    return settings.data_dir / "design-images" / f"{key}.webp"


def _cover_url(tag: str) -> str | None:
    match = _SOURCE.search(tag)
    return unescape(match[1]) if match else None


def local_html(body: str | None) -> str | None:
    def local(match: re.Match) -> str:
        url = _cover_url(match[0])
        if url and _allowed(url):
            key = key_for(url)
            path = asset_path(key)
            if path is not None and path.is_file():
                return f'<img src="{_PREFIX}{key}.webp" alt="" loading="lazy">'
        return ""

    return _IMAGES.sub(local, body) if body else body


def _download(url: str) -> bytes | None:
    with http_client(8, url) as client:
        for _ in range(3):
            # Revalidate the destination before following any CDN redirect.
            if not _allowed(url):
                return None
            with client.stream("GET", url, follow_redirects=False,
                               headers={"User-Agent": NEUTRAL_USER_AGENT, "Accept": "image/*"}) as response:
                if response.is_redirect and (location := response.headers.get("location")):
                    url = urljoin(url, location)
                    continue
                if response.status_code != 200 or not response.headers.get("content-type", "").startswith("image/"):
                    return None
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    if len(data) + len(chunk) > _MAX_BYTES:
                        return None
                    data.extend(chunk)
                return bytes(data)
    return None


def _save(url: str) -> bool:
    path = asset_path(key_for(url))
    if path is None or path.is_file():
        return False
    temporary = None
    try:
        data = _download(url)
        if not data:
            return False
        with Image.open(BytesIO(data)) as image:
            if image.width * image.height > _MAX_PIXELS:
                return False
            cover = ImageOps.exif_transpose(image)
            cover.thumbnail((1600, 1600))
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as output:
                temporary = Path(output.name)
                cover.save(output, format="WEBP", quality=86)
        temporary.replace(path)
        return True
    except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError) as exc:
        log.debug("Design cover download failed (%s)", type(exc).__name__)
        return False
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def cache_covers(bodies) -> int:
    urls = {
        url for body in bodies for match in _IMAGES.finditer(body or "")
        if (url := _cover_url(match[0])) and _allowed(url)
    }
    if not urls:
        return 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        return sum(pool.map(_save, urls))
