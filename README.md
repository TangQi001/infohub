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

### 每日日报

一份当天的中文日报：概览、大纲、按主题分类的叙述，右上角可下载 PDF。
侧栏「日报」进去。

写日报的不是容器，是宿主机上的 `pi`。原因很直接：api 和 worker 是容器，
`pi` 是宿主机上的二进制，把 agent CLI 塞进 api 镜像等于把模型凭据也塞进去，
还要给一个对外服务的进程执行它的权力。所以分成三段：

    worker   到点往 daily_reports 里排一行 pending
    api      提供当天的语料，接收写好的结果
    runner   宿主机上认领这一行，调 pi，把 JSON 回填

```bash
# 1. .env 里填 INFOHUB_AI_BASE_URL / INFOHUB_AI_API_KEY / INFOHUB_AI_MODEL
#    （结尾的 /v1 不能省），设置 → 每日日报 填 provider 和 model
# 2. 装 runner 的定时器（每 2 分钟看一次队列）
cp ops/systemd/infohub-report.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now infohub-report.timer
# 3. 手动跑一天试试
python3 ops/report_runner.py --date 2026-09-08
```

界面上点「重新生成」也是往同一个队列里排，runner 两分钟内接走。

PDF 由 WeasyPrint 在 api 容器里排版，中文字形来自镜像里的 `fonts-noto-cjk`
—— 不装这个字体 PDF 照样能生成，只是全是方框。

**换模型时注意 provider 的协议。** `report_provider` 指向的那条 pi provider，
`api` 必须是 `openai-completions`。同一个网关往往同时开着 `/v1/responses` 和
`/v1/chat/completions` 两条路，但**两边的模型清单不一样**：实测 nai 网关的
`/v1/responses` 认 `gpt-6-astra` 而不认 `glm-5.3-flash`（404），
`/v1/chat/completions` 两个都认。pi 对没注册的模型只会警告一句就照发，
所以这类错会以一个光秃秃的 404 收场，不会告诉你是协议选错了。

### 痛点雷达

给社区内容打分：是不是真痛点、有没有人已经在为它付费、有多严重、你能不能做。
0-100 的综合分在服务端算，不问模型要 —— 问模型要 0-100，拿回来的数会在批次之间
漂移并且全堆在 70 附近；只问它四个有界的判断再自己做算术，星期二的排名和星期一
才是同一个意思。

按源开关（订阅源的 ⋯ → 痛点扫描），Reddit 和国内社区源默认开着。
不默认全开是因为给整条时间线打分等于花钱让模型确认一条 release note 不是痛点。

### 社区源

**Reddit** 走 Atom 端点，不走 `.json` —— 实测从这类主机出去，
`/r/SaaS/new.json` 返回 403 反爬墙，`/r/SaaS/new/.rss` 返回 200 真数据。
代价是拿不到 score 和评论数（Atom 里没有），正文是全的。

限流是要围着设计的，不是边界情况：实测第一发 200，20 秒后再发 429，
至少持续一分钟。所以采集器在一轮里每个版块之间强制等 75 秒，
并且 429 记成「暂时不可用」而不是失败 —— 后者连错 10 次会把源自动停用，
几轮正常的 429 就足以把所有 Reddit 源关掉。

源写法：`SaaS`、`SaaS:hot`、`Entrepreneur:top:week`、`search:关键词`。

**国内平台**（小红书 / 抖音 / 快手 / B站 / 微博 / 贴吧 / 知乎）走 MediaCrawler 边车，
需要你本人登录一次。见 [ops/mediacrawler/README.md](ops/mediacrawler/README.md)。

### 侧栏分组

分组是真实的行（`folders` 表），不是从订阅源的 folder 字段里推出来的集合 ——
推出来的分组没法排序、改名，也没法先建一个空的再往里拖。
拖订阅源换组、拖分组换顺序、改名、换图标、折叠都在侧栏里直接做。
删除分组默认把里面的源移到「未分组」而不是一起删：误删的代价应该是拖回来，
不是重新订阅一遍。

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
