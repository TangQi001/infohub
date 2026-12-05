"""GitHub Trending collector.

GitHub publishes no API for the trending page, so this parses the HTML. The
feed's external_id encodes the query: "" for all languages, "python" for a
language, optionally suffixed with a window -- "python:weekly".

"search:<GitHub search query>" switches to the public search API instead, e.g.
"search:topic:agent-skills". It finds repos created in the last 90 days, ordered
by stars, and records each repo's licence -- downstream writers should only adapt
permissively licensed projects, and the trending page does not show licences.
Unauthenticated search allows 10 requests a minute, plenty for a few feeds.
"""
from __future__ import annotations

import re
from html import escape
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
        if (feed.external_id or "").startswith("search:"):
            return self._search(feed)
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

    SEARCH_WINDOW_DAYS = 90

    def _search(self, feed: Feed) -> list[EntryDraft]:
        query = feed.external_id[len("search:"):].strip()
        if not query:
            raise RuntimeError("empty GitHub search query")
        since = (date.today() - timedelta(days=self.SEARCH_WINDOW_DAYS)).isoformat()
        with http_client() as client:
            resp = client.get(
                "https://api.github.com/search/repositories",
                params={"q": f"{query} created:>={since}", "sort": "stars", "order": "desc", "per_page": 30},
                headers={"Accept": "application/vnd.github+json"},
            )
            resp.raise_for_status()
            items = resp.json().get("items") or []

        if not feed.site_url:
            feed.site_url = f"https://github.com/search?q={query}&type=repositories&s=stars"

        bucket = date.today().isoformat()
        midnight = datetime.combine(date.today(), time.min, tzinfo=timezone.utc)
        drafts: list[EntryDraft] = []
        for rank, repo in enumerate(items, start=1):
            full_name = repo.get("full_name")
            if not full_name or repo.get("fork") or repo.get("archived"):
                continue
            description = (repo.get("description") or "").strip()
            licence = ((repo.get("license") or {}).get("spdx_id") or "NOASSERTION").strip()
            created = (repo.get("created_at") or "")[:10]
            topics = ", ".join((repo.get("topics") or [])[:8])
            meta = " · ".join(x for x in (
                repo.get("language") or "",
                f"★ {repo.get('stargazers_count', 0):,}",
                f"License: {licence}",
                f"created {created}" if created else "",
            ) if x)
            text = "\n\n".join(x for x in (description, meta, f"Topics: {topics}" if topics else "") if x)
            html = (
                f"<p>{escape(description)}</p>"
                f"<p><small>{escape(meta)}</small></p>"
                + (f"<p><small>Topics: {escape(topics)}</small></p>" if topics else "")
                + f'<p><a href="https://github.com/{full_name}">github.com/{full_name}</a></p>'
            )
            drafts.append(EntryDraft(
                external_id=f"{full_name}@{bucket}",
                title=f"#{rank} {full_name}",
                url=f"https://github.com/{full_name}",
                author=full_name.split("/")[0],
                content_html=html,
                content_text=text,
                published_at=midnight - timedelta(seconds=rank),
            ))
        if not drafts:
            raise RuntimeError(f"GitHub search returned no repositories for {query!r}")
        return drafts
