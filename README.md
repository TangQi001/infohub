# InfoHub

One timeline over the things you actually read: RSS/Atom subscriptions, Telegram
channels, GitHub Trending and Hacker News — self-hosted, with optional AI
summaries and free translation.

Sources that have nothing in common on the wire are normalised into two tables
(`feeds` and `entries`), so the reader does not care where an item came from and
adding a new kind of source means writing one collector.

> The reader UI is in Simplified Chinese. Strings are inline in the components
> rather than behind an i18n layer; there is no language switch yet.

## Quick start

```bash
cp .env.example .env      # edit POSTGRES_PASSWORD at minimum
docker compose up -d
```

Open <http://localhost:8099>. GitHub Trending and Hacker News are seeded on first
run, so the timeline fills in within a minute or two — nothing else to configure.

## Optional features

Everything below is off by default and the app runs fine without it.

### Telegram

```bash
# 1. Put your api_id / api_hash from https://my.telegram.org into .env
#    and set INFOHUB_TELEGRAM_ENABLED=true
# 2. Log in once (interactive: phone, code, 2FA). Prints your chat ids.
docker compose run --rm worker python -m app.tg_login
# 3. Restart the worker, then add chats as feeds in the UI (+ -> Telegram)
docker compose up -d worker
```

The session file lives in the `app_data` volume, never in the repository.

### AI summaries

Set `INFOHUB_AI_ENABLED=true` plus a key. Any OpenAI-compatible endpoint works —
OpenAI, DeepSeek, a local gateway. Summaries are generated on demand when you
press *Summarise*, never in bulk during collection.

### Translation

`INFOHUB_TRANSLATE_PROVIDER=google` is free and needs no key. It calls
`clients5.google.com` (`client=dict-chrome-ex`) rather than the
`translate.googleapis.com?client=gtx` endpoint most tutorials use: gtx is so
heavily used that it returns a hard `429` from any shared, proxied or datacenter
IP — measured, not assumed — while clients5 answers normally. gtx is still tried
as a fallback.

If both are rate limited where you run this, set `libre` with
`INFOHUB_TRANSLATE_URL` pointing at your own LibreTranslate, or `none` to hide
the button.

### Behind a proxy

Set `INFOHUB_HTTP_PROXY` if the host needs one to reach Telegram or GitHub.
It is applied to every collector and to Telethon.

## Feed identifiers

| Kind | `external_id` | Example |
| --- | --- | --- |
| `rss` | feed URL | `https://news.ycombinator.com/rss` |
| `telegram` | chat id or @name | `-1001234567890`, `@durov` |
| `github_trending` | `language:window` | `` (all), `python:daily`, `rust:weekly` |
| `hackernews` | `front_page` or `story:N` | `front_page`, `story:100` |
| `twitter` | account handle, no `@` | `dotey`, `simonw` |

### A note on X / Twitter

X has no free feed, and as of September 2026 no public bridge works either.
Measured from a proxied host: every surviving Nitter instance returns 403/429/502,
`twiiit.com` 403s, and `rsshub.app`'s twitter route is gone — Nitter itself was
served a cease-and-desist in August 2026 and its repository is archived.

So this project ships **no built-in X endpoint**. Set `twitter_bridge` in the
settings page to whatever bridge you have, using `{handle}` as the placeholder:

```
self-hosted RSSHub   https://your-rsshub/twitter/user/{handle}
self-hosted Nitter   https://your-nitter/{handle}/rss
a paid provider      https://provider.example/feed?user={handle}
```

Until it is set, `twitter` feeds fail loudly with that instruction rather than
quietly returning nothing. Where a person also publishes somewhere with a real
feed — a blog, a newsletter — subscribing to that is both more reliable and more
complete than scraping their timeline.

Any feed — Telegram included — is also exposed as standard RSS at
`/api/feeds/{id}/rss.xml`, so other readers can subscribe to sources that have no
feed of their own.

## Keyboard

`j` / `k` next & previous · `o` open original · `m` toggle read · `s` star ·
`u` unread-only · `r` refresh · `,` settings · `?` help

## Settings

Most options are editable from the settings page (`,`) rather than `.env`:

- **Stored per browser**: theme (light / dark / system), article text size,
  mark-as-read on open, auto-translate, auto-summarise.
- **Stored on the server**: translation provider and default target language,
  AI endpoint / key / model, per-source collection intervals, retention.

Collection intervals take effect within a minute — the worker re-reads them and
reschedules itself, so no restart is needed. Environment variables remain the
defaults used to seed a fresh deployment.

## Layout

```
backend/app/
  collectors/   one module per source kind; each returns EntryDraft objects
  services/     ai.py (summaries), translate.py
  api/routes.py REST surface used by the web UI
  worker.py     APScheduler process; runs collection and pruning
web/src/        React + Vite reader (sidebar / list / article)
```

## Configuration

All configuration is environment variables read from `.env` (see
`.env.example`). Nothing is tied to a particular machine: no absolute host paths
and no credentials in the source tree. `.env` and `*.session` are gitignored.

## Notes

- Feed content is rendered as-is rather than sanitised, because a feed reader
  that strips markup is not a feed reader. It is single-user and self-hosted —
  subscribe to sources you trust.
- `INFOHUB_AUTH_TOKEN` adds a bearer-token gate. Leave it empty on a home LAN or
  behind a VPN; set it before exposing the port to the internet.
- Entries older than `INFOHUB_RETENTION_DAYS` are pruned daily. Starred entries
  are always kept.
