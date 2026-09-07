"""Translation.

Two free options, chosen with INFOHUB_TRANSLATE_PROVIDER:

  google  -- the unauthenticated endpoint the Google Translate web page itself
             calls. No key, no cost, but it is rate limited and unofficial, so
             treat failures as normal and never block on it.
  libre   -- a LibreTranslate instance you host (or any public one). Set
             INFOHUB_TRANSLATE_URL to its base URL.

Translation is always on demand: entries are translated when the reader asks
for one, never in bulk during collection. Translating everything would burn the
rate limit on articles nobody opens.
"""
from __future__ import annotations

import html
import logging

import httpx

from ..config import settings

logger = logging.getLogger(__name__)

# Both endpoints take the text as a GET query parameter, so the real ceiling is
# the URL length once percent-encoding has inflated CJK to ~9 bytes a character.
# 1000 keeps the worst case comfortably inside it.
CHUNK = 1000


class TranslationUnavailable(RuntimeError):
    pass


def _cjk_ratio(text: str) -> float:
    """Share of characters that are CJK ideographs."""
    letters = [c for c in text if not c.isspace() and not c.isdigit() and c.isprintable()]
    if not letters:
        return 0.0
    cjk = sum(1 for c in letters if "一" <= c <= "鿿")
    return cjk / len(letters)


def already_in_target(text: str, target: str) -> bool:
    """Cheap guard so Chinese sources are not 'translated' into Chinese.

    Deliberately a heuristic, not a language-detection dependency: the only
    question that matters is whether spending a request would change anything,
    and for a zh target a body that is already a third ideographs would not.
    """
    if not text:
        return True
    if target.lower().startswith("zh"):
        return _cjk_ratio(text) > 0.3
    # For non-CJK targets, assume a mostly-CJK text does need translating and
    # anything else might already be right -- err toward translating.
    return False


def _google_chunk(client: httpx.Client, chunk: str, target: str) -> str:
    """Translate one chunk, preferring the endpoint that is not rate limited.

    `translate.googleapis.com?client=gtx` is the one every tutorial uses, which
    is exactly why it answers 429 from any shared or datacenter IP. The
    `clients5` + `dict-chrome-ex` endpoint serves the same model and, measured
    from a proxied host that gets a hard 429 on gtx, answers 200. Keep gtx as a
    fallback in case clients5 is the one that breaks.
    """
    try:
        resp = client.get(
            "https://clients5.google.com/translate_a/t",
            params={"client": "dict-chrome-ex", "sl": "auto", "tl": target, "q": chunk},
        )
        resp.raise_for_status()
        payload = resp.json()
        # Shape: [[translated, detected_lang]]
        if isinstance(payload, list) and payload and isinstance(payload[0], list):
            return str(payload[0][0])
        if isinstance(payload, list) and payload and isinstance(payload[0], str):
            return payload[0]
        raise ValueError(f"unexpected shape: {payload!r:.120}")
    except (httpx.HTTPError, ValueError, IndexError, KeyError) as first_error:
        logger.info("clients5 translate failed (%s); falling back to gtx", first_error)
        resp = client.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": target, "dt": "t", "q": chunk},
        )
        resp.raise_for_status()
        payload = resp.json()
        # Shape: [[[translated, original, ...], ...], ...]
        return "".join(seg[0] for seg in payload[0] if seg and seg[0])


def _google(text: str, target: str) -> str:
    out: list[str] = []
    with httpx.Client(timeout=20.0, proxy=settings.proxy_or_none) as client:
        for i in range(0, len(text), CHUNK):
            out.append(_google_chunk(client, text[i : i + CHUNK], target))
    return html.unescape("".join(out))


def _libre(text: str, target: str, base_url: str) -> str:
    base = (base_url or "").rstrip("/")
    if not base:
        raise TranslationUnavailable("LibreTranslate URL is not set (Settings -> Translation)")
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(
            f"{base}/translate",
            json={"q": text, "source": "auto", "target": target, "format": "text"},
        )
        resp.raise_for_status()
        return resp.json()["translatedText"]


def translate(text: str, target: str | None = None, conf: dict | None = None) -> str:
    """Translate text. `conf` is the runtime settings dict; env is the fallback."""
    conf = conf or {}
    provider = str(conf.get("translate_provider") or settings.translate_provider or "none").lower()
    if provider == "none":
        raise TranslationUnavailable("translation is disabled (Settings -> Translation)")
    text = (text or "").strip()
    if not text:
        return ""

    target = target or conf.get("translate_target_lang") or settings.translate_target_lang
    try:
        if provider == "google":
            return _google(text, target)
        if provider == "libre":
            return _libre(text, target, conf.get("translate_url") or settings.translate_url)
    except httpx.HTTPError as exc:
        raise TranslationUnavailable(f"{provider} translation failed: {exc}") from exc
    raise TranslationUnavailable(f"unknown provider {provider!r}")
