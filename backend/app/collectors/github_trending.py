"""GitHub Trending collector.

GitHub publishes no API for the trending page, so this parses the HTML. The
feed's external_id encodes the query: "" for all languages, "python" for a
language, optionally suffixed with a window -- "python:weekly".
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone

from bs4 import BeautifulSoup

from ..models import Feed
from .base import Collector, EntryDraft, http_client


def _parse_spec(external_id: str) -> tuple[str, str]:
    """"python:weekly" -> ("python", "weekly"); "" -> ("", "daily")."""
    spec = (external_id or "").strip()
    language, _, since = spec.partition(":")
    return language.strip(), (since.strip() or "daily")


class GithubTrendingCollector(Collector):
    kind = "github_trending"

    def fetch(self, feed: Feed) -> list[EntryDraft]:
        language, since = _parse_spec(feed.external_id)
        url = f"https://github.com/trending/{language}" if language else "https://github.com/trending"

        with http_client() as client:
            resp = client.get(url, params={"since": since})
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")

        if not feed.site_url:
            feed.site_url = str(resp.url)

        # One "bucket" per run: a repo that trends again tomorrow should show up
        # again, so the day is part of the dedupe key.
        bucket = date.today().isoformat()
        midnight = datetime.combine(date.today(), time.min, tzinfo=timezone.utc)

        drafts: list[EntryDraft] = []
        for rank, article in enumerate(soup.select("article.Box-row"), start=1):
            anchor = article.select_one("h2 a")
            if not anchor or not anchor.get("href"):
                continue
            full_name = anchor["href"].strip("/")

            description_el = article.select_one("p")
            description = description_el.get_text(strip=True) if description_el else ""

            lang_el = article.select_one('[itemprop="programmingLanguage"]')
            repo_lang = lang_el.get_text(strip=True) if lang_el else ""

            stars_total = ""
            star_link = article.select_one(f'a[href="/{full_name}/stargazers"]')
            if star_link:
                stars_total = star_link.get_text(strip=True)

            period_stars = ""
            period_el = article.select_one("span.d-inline-block.float-sm-right")
            if period_el:
                period_stars = re.sub(r"\s+", " ", period_el.get_text(strip=True))

            meta = " · ".join(x for x in (repo_lang, f"★ {stars_total}" if stars_total else "", period_stars) if x)
            text = f"{description}\n\n{meta}".strip()
            html = (
                f'<p>{description}</p>'
                f'<p><small>{meta}</small></p>'
                f'<p><a href="https://github.com/{full_name}">github.com/{full_name}</a></p>'
            )

            drafts.append(
                EntryDraft(
                    external_id=f"{full_name}@{bucket}",
                    title=f"#{rank} {full_name}",
                    url=f"https://github.com/{full_name}",
                    author=full_name.split("/")[0],
                    content_html=html,
                    content_text=text,
                    # Every repo on a page shares one date, which would make the
                    # newest-first timeline drop the ranking entirely. Offsetting
                    # by rank keeps #1 at the top without inventing a fake day.
                    published_at=midnight - timedelta(seconds=rank),
                )
            )
        if not drafts:
            raise RuntimeError("trending page returned no repositories (layout changed?)")
        return drafts
