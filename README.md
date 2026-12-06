# InfoHub

[简体中文](README.zh-CN.md) · License: [AGPL-3.0](LICENSE)

A self-hosted reading and content workspace. InfoHub pulls the things you read
into one timeline -- RSS/Atom, Telegram channels, GitHub Trending, Hacker News,
Reddit, V2EX, X, Chinese hot lists -- and adds optional AI summaries, free
translation, a daily digest and a pain-point radar. On top of the reader sits
**CreateHub**: upload material, build node-based pipelines, review drafts on a
desk and publish to Douyin, Kuaishou, Xiaohongshu, Bilibili, Zhihu and CSDN
through a headless browser.

> The UI is in Simplified Chinese. There is no language switch yet.

It is multi-user: everyone logs in, the first admin is created on first start,
members only see their own subscriptions, uploads, drafts and platform accounts.

## Quickstart

Requirements: a Linux host with Docker and the Compose v2 plugin.

```bash
git clone https://github.com/<you>/infohub.git && cd infohub
./scripts/install.sh            # or ./scripts/install.sh --browser, see below
```

`install.sh` creates `.env` from `.env.example`, generates the database
password, the runner token, the session-vault key and the admin password,
creates the asset directory, builds the images and waits until the UI answers.
Running it again is safe: it only fills in what is missing.

Prefer doing it by hand?

```bash
cp .env.example .env
# set POSTGRES_PASSWORD (required) and anything else you need
docker compose up -d --build
```

Open <http://localhost:8099> (the port is `INFOHUB_PORT`).

### First login

- User name: `INFOHUB_ADMIN_USER` (default `admin`).
- Password: `INFOHUB_ADMIN_PASSWORD` from `.env`. If it was left empty, a random
  one is generated on first start and written to
  `$INFOHUB_STORE/app/initial-admin-password.txt` (and to the `api` log). Change
  it after logging in, then delete that file.

### Sign-up

Self-registration is **closed** by default: only admins create accounts (👤 ->
用户管理). Change it in 设置 -> 注册与会员 -> 注册方式: `open` (anyone),
`invite` (invite code or a valid redeem code) or `closed`.

### Optional profiles

| Profile | What it adds | How to enable |
| --- | --- | --- |
| `browser` | A Chromium container for QR-code logins, the encrypted session vault, publishing to video and article platforms, Dribbble and keyword search on Chinese platforms | `./scripts/install.sh --browser`, or `COMPOSE_PROFILES=browser` in `.env` |

Without the `browser` profile, logins and the publish queue simply wait;
everything else works.

Video rendering needs an external rendering engine, which is not part of this
repository. Without one, video tasks stay queued; uploads, pipelines, the
review desk and publishing of existing media still work.

### China mirrors

The images build against the official Debian, PyPI and npm registries. From
mainland China, set these in `.env` before building:

```bash
INFOHUB_APT_MIRROR=mirrors.aliyun.com
INFOHUB_PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
INFOHUB_NPM_REGISTRY=https://registry.npmmirror.com
```

They are passed to the Dockerfiles as build args (`APT_MIRROR`,
`PIP_INDEX_URL`, `NPM_REGISTRY`); empty means official sources.

## Configuration

Everything is in `.env`; `.env.example` documents each variable. The important
ones:

| Variable | Default | Meaning |
| --- | --- | --- |
| `INFOHUB_STORE` | `./store` | Asset directory: Postgres data, uploads, finished videos, session vault key. Back it up. |
| `INFOHUB_PORT` | `8099` | Port the web UI is published on |
| `POSTGRES_PASSWORD` | -- | Required. `install.sh` generates one |
| `TZ` | `Asia/Shanghai` | Time zone used for "a day" (digest, quotas) |
| `COMPOSE_PROFILES` | empty | Optional services, e.g. `browser` |
| `INFOHUB_COOKIE_SECURE` | `false` | Turn on once the site is served over HTTPS |
| `INFOHUB_SECRET_KEY` | generated | Key for the encrypted session vault and stored secrets |
| `INFOHUB_HTTP_PROXY` | empty | Outbound proxy for collectors (e.g. `http://host.docker.internal:7890`) |

Most runtime options (AI providers, collection intervals, translation, digest
time, publishing windows) live in the settings center (`,`) and are stored in
the database, not in `.env`.

## Features

- **Reader**: folders, drag and drop, right-click menus, unread / starred,
  original / translation / bilingual view, full-text extraction for sites that
  only publish excerpts, per-source RSS output at `/api/feeds/{id}/rss.xml`.
- **AI** (optional): register any OpenAI-compatible gateway under 设置 -> AI
  供应商, then pick models per feature. Summaries, AI reading pages, the daily
  digest (with PDF export) and pain-point scoring all go through PydanticAI;
  usage is recorded per user and per purpose.
- **Translation**: `google` works without a key; `libre` points at your own
  LibreTranslate; `ai` uses your configured model.
- **Telegram**: put `api_id` / `api_hash` in `.env`, set
  `INFOHUB_TELEGRAM_ENABLED=true`, log in once with
  `docker compose run --rm worker python -m app.tg_login`, then add chats as
  feeds.
- **X**: the `twitter` and `x_search` kinds call x.com's web API with one
  account's `auth_token` (use a throwaway account), or fall back to a bridge
  (self-hosted RSSHub / Nitter) you configure.
- **CreateHub**: material uploads, node-based video pipelines, review desk,
  publish queue with time windows and daily caps, article publishing to Zhihu
  and CSDN.
- **API and MCP**: admins and members create scoped, expiring tokens under
  设置 -> API 与令牌 and call the API with `Authorization: Bearer <token>`.
  `GET /api/integrations/api/catalog` and `/openapi.json` list what a token may
  call; `/api/mcp` exposes the same tools over MCP.
- **External Agent** (optional): hand AI work to Codex or Claude Code running
  on your own machine, on your own subscription. InfoHub only queues jobs and
  collects answers; a small runner ([scripts/agent-runner/](scripts/agent-runner/README.md))
  long-polls `/api/ai/jobs/next`, calls the local CLI and posts the result.
  Admins add a provider of type "external" to use it for site-wide jobs;
  each user can switch their own summaries / digests to it under 设置 -> AI
  供应商 -> 外部 Agent.
- **Plugins**: the demand radar, automations, daily digest, pain radar and
  other tools are plugins with two switches under 设置 -> 插件: *enabled*
  (API, background jobs and sidebar entry go away together, no restart) and
  *exposed* (external agents may read and trigger it with a token / MCP via
  `list_plugins`, `plugin_read`, `plugin_action`). Admins can also add a data
  plugin with no backend code: an external script pushes items to
  `/api/plugins/{id}/items`, a custom HTML page (sandboxed iframe) shows them,
  and its buttons queue requests the script picks up from
  `/api/plugins/{id}/requests/next`.

### Feed identifiers

| Kind | `external_id` | Example |
| --- | --- | --- |
| `rss` | feed URL | `https://news.ycombinator.com/rss` |
| `telegram` | chat id or @name | `@durov` |
| `github_trending` | `language:window` | `python:daily`, `rust:weekly` |
| `hackernews` | `front_page`, `story:N`, `search:"phrase"`, `ask:"phrase"` | `ask:"is there a tool"` |
| `reddit` | `sub[:sort[:window]]` or `search:term` | `SaaS`, `Entrepreneur:top:week` |
| `twitter` | account handle, no `@` | `simonw` |
| `x_search` | X search query | `"is there a tool" -filter:links lang:en` |
| `v2ex` | `node[:ask\|gig]` | `qna:ask` |
| `push` | any id; filled by `POST /api/feeds/{id}/entries` | `my-collector` |

## Operations

```bash
git pull && bash scripts/upgrade.sh   # rebuild and restart, keeps .env and assets
python3 scripts/backup.py --help # backup / verify / restore the asset directory
```

The Android app (a WebView shell with downloads and auto-update) lives in
[android/](android/README.md).

## Layout

```
backend/app/
  collectors/   one module per source kind
  services/     AI, translation, digest, pipelines, tenancy, settings
  api/          REST surface used by the web UI
  modules/      browser sessions and publishing (the "browser" container)
  worker.py     scheduler: collection, digest, pipelines, pruning
web/src/        React + Vite + Tailwind UI
android/        Kotlin WebView app
ops/, pipeline/ optional host-side runners
scripts/        install, upgrade, backup
```

## Development

```bash
# backend tests (no network, no database needed)
cd backend && python -m unittest discover -s tests
# web
cd web && npm ci && npx tsc --noEmit && npx vite build
```

Enable the pre-commit scan for keys, tokens and personal paths with
`git config core.hooksPath .githooks` (`python3 scripts/check-sensitive.py`;
put your own deny list in an untracked `.sensitive.local`). CI runs the same
generic rules.

The Vite dev server (`npm run dev`) proxies `/api` to `localhost:8000`, so run
the API there (or in the `api` container with the port published). See
[CONTRIBUTING.md](CONTRIBUTING.md).

## Security

See [SECURITY.md](SECURITY.md). Please report vulnerabilities privately.

## License

InfoHub is licensed under the GNU Affero General Public License v3.0. If you
run a modified version as a network service, you must offer its source to the
users of that service. Third-party notices: `web/public/third-party-notices.txt`
and `backend/app/modules/publish/NOTICE.md`.
