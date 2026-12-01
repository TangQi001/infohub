"""One network policy for discovery, subscriptions and article retrieval."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from ...collectors.base import http_client
from ...config import settings
from . import Document, PageFetchError

MAX_BYTES = 8 * 1024 * 1024
MAX_REDIRECTS = 5


def _browser_fingerprint_document(url: str, *, timeout: float) -> Document:
    """Fetch Cloudflare-protected public pages with a Chrome TLS fingerprint.

    OpenAI's public site returns a challenge to httpx and to Chromium in our
    egress environment, while the same unauthenticated page is available to a
    normal Chrome fingerprint.  Keep this narrow to that host and retain the
    existing redirect and size checks.
    """
    from curl_cffi import requests as curl_requests

    current = url
    for _ in range(MAX_REDIRECTS + 1):
        response = None
        # Cloudflare occasionally assigns a challenge to one fingerprint and
        # accepts the next one. Keep the retry bounded and still use a normal
        # browser fingerprint for every request.
        for fingerprint in ("chrome", "chrome124", "chrome131"):
            candidate = curl_requests.get(
                current,
                impersonate=fingerprint,
                proxy=settings.proxy_or_none,
                timeout=timeout,
                allow_redirects=False,
                headers={"Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8"},
            )
            response = candidate
            if candidate.status_code != 403 or candidate.headers.get("cf-mitigated") != "challenge":
                break
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("location")
            if not location:
                raise PageFetchError("网页重定向缺少目标地址")
            current = validate_url(urljoin(current, location))
            continue
        if response.status_code >= 400:
            raise PageFetchError(
                f"网站要求登录或拒绝访问（HTTP {response.status_code}）",
                retryable=response.status_code in {408, 425, 429} or response.status_code >= 500,
                render=response.status_code in {401, 403, 419},
            )
        body = response.content
        if len(body) > MAX_BYTES:
            raise PageFetchError("网页超过 8 MB，已停止下载")
        mime = response.headers.get("content-type", "text/html").lower()
        encoding = response.encoding or "utf-8"
        return Document(current, body.decode(encoding, errors="replace"), mime)
    raise PageFetchError("网页重定向次数过多")


def validate_url(url: str, *, resolve: bool = True) -> str:
    try:
        parsed = urlsplit(url.strip())
        host = (parsed.hostname or "").rstrip(".").lower()
        port = parsed.port
        if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
            raise ValueError("需要不含账号密码的 http(s) 网址")
        if len(url) > 2000 or "." not in host and ":" not in host or host.endswith((".localhost", ".local", ".internal")):
            raise ValueError("只支持公开网站的网址")
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            addresses = [ipaddress.ip_address(row[4][0]) for row in socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)] if resolve else []
        if any(not addr.is_global for addr in addresses):
            raise ValueError("不允许抓取本机、内网或保留地址")
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))
    except socket.gaierror as exc:
        raise PageFetchError("网站域名暂时无法解析", retryable=True) from exc
    except (ValueError, TypeError) as exc:
        raise PageFetchError(str(exc)) from exc


def fetch_document(url: str, *, timeout: float = 20) -> Document:
    url = validate_url(url)
    if (urlsplit(url).hostname or "").lower().endswith("openai.com"):
        try:
            return _browser_fingerprint_document(url, timeout=timeout)
        except PageFetchError:
            raise
        except Exception as exc:
            raise PageFetchError(f"网页连接失败（{type(exc).__name__}）", retryable=True, render=True) from exc
    try:
        for _ in range(MAX_REDIRECTS + 1):
            with http_client(timeout, url=url) as client:
                with client.stream("GET", url, follow_redirects=False, headers={
                    "Accept": "text/html,application/xhtml+xml,application/rss+xml,application/atom+xml,text/plain;q=0.9,*/*;q=0.5",
                    "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
                }) as response:
                    status = response.status_code
                    if status in {301, 302, 303, 307, 308}:
                        if not response.headers.get("location"):
                            raise PageFetchError("网页重定向缺少目标地址")
                        url = validate_url(urljoin(url, response.headers["location"]))
                        continue
                    if status >= 400:
                        reason = "网站要求登录或拒绝访问" if status in {401, 403, 419} else "网站暂时限流" if status == 429 else "网页不存在" if status in {404, 410} else "网站返回错误"
                        raise PageFetchError(f"{reason}（HTTP {status}）", retryable=status in {408, 425, 429} or status >= 500,
                                             render=status in {401, 403, 419})
                    mime = response.headers.get("content-type", "text/html").lower()
                    if not any(t in mime for t in ("html", "xml", "text/", "json")):
                        raise PageFetchError(f"此链接不是网页或文本（{mime.split(';')[0]}）")
                    chunks, length = [], 0
                    for chunk in response.iter_bytes():
                        length += len(chunk)
                        if length > MAX_BYTES:
                            raise PageFetchError("网页超过 8 MB，已停止下载")
                        chunks.append(chunk)
                    body = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
                    return Document(url, body, mime)
        raise PageFetchError("网页重定向次数过多")
    except httpx.HTTPError as exc:
        raise PageFetchError(f"网页连接失败（{type(exc).__name__}）", retryable=True, render=True) from exc
