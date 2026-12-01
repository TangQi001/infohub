# InfoHub

2026-10-13：运行统一为 compose，支持用户管线与偏好、密钥加密、两种分镜方式、备份恢复。
当前约定见 [重构收尾说明](docs/reconstruction-20261013.md)。运行不再依赖宿主机的日报、出片和状态采集定时器。


One timeline over the things you actually read: RSS/Atom subscriptions, Telegram
channels, GitHub Trending and Hacker News — self-hosted, with optional AI
summaries and free translation.

Sources that have nothing in common on the wire are normalised into two tables
(`feeds` and `entries`), so the reader does not care where an item came from and
adding a new kind of source means writing one collector.

> The reader UI is in Simplified Chinese. Strings are inline in the components
> rather than behind an i18n layer; there is no language switch yet.

## 一键部署（CreateHub：采集 → 处理 → 出片 → 发布）

```bash
bash scripts/install.sh            # 采集、处理、稿件台、发布
bash scripts/install.sh --engine   # 再加上出片引擎 beatreel
```

它会生成 `.env`（数据库密码、接口口令、登录态加密钥匙、管理员密码都随机生成），建资产目录，构建并启动，
最后打印网页地址。再跑一次是安全的：只补没填的。模块清单在网页「设置 → 平台 → 模块」，
各模块的边界见 `docs/modules.md`。

## Quick start（只要阅读器）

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

The session file lives in INFOHUB_STORE/app through a bind mount, outside the repository in production.

### AI summaries

在设置中心「AI 供应商」登记网关、协议、模型和 key，然后选择默认模型并启用摘要。
摘要按需生成，所有调用由 PydanticAI 统一记录用途和 token；密钥加密存入数据库。

### 每日日报

中文日报包含概览、大纲和按主题整理的内容，支持下载 PDF。
worker 到北京时间配置的钟点后排队，并由同一容器的 PydanticAI 代理写稿、验证和保存，
不再使用 pi、宿主机日报 runner 或 systemd 定时器。

管理员在「AI 供应商」填写网关与 key，在「日报与 AI」选择供应商/模型，
再启用日报；网页的重新生成按钮使用同一队列。
供应商支持 chat / responses 两种协议，选择网关实际支持的协议和模型。

PDF 由 api 容器内的 WeasyPrint 排版，镜像包含中文字体 fonts-noto-cjk。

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
注意 MediaCrawler 的许可证禁止商用。

### 需求雷达

从 InfoHub 侧栏打开「需求雷达」。本机 Codex CLI 调用 `gpt-6.1-terra`，从最近 14 天的 Ask HN 公开帖子中整理软件工具和自动化机会。卡片附原帖、目标人群、工具构想和验证动作。管理员可点「生成新一轮」，宿主机也会在上一轮结束约 24 小时后自动生成。

生成器在 [ops/demand_radar.py](ops/demand_radar.py)。运行宿主需要已登录的 Codex CLI 和现有的 `~/.config/infohub/runner.env` 机器口令。用 `bash ops/install-units.sh` 安装服务单元，再用 `systemctl --user enable --now infohub-demand-radar.timer` 启用生成。把服务的 InfoHub 地址和 Codex 路径设成宿主实际使用的值。

旧「需求雷达」分组的订阅暂停采集和打分，历史条目保留在数据库，常规阅读列表隐藏旧分组及其内容。

### 审美专栏

侧栏「审美」分组：Behance 精选、Dribbble 热门、Awwwards 每日最佳网站，每天过了设定钟点各抓一轮
（默认 Europe/London 早上 8 点，「设置中心 → 信息采集 → 审美专栏」可改），选中分组或其中的源时显示为按天分组的图片墙，
点开是大图加中英对照，←/→ 切换、Esc 关闭。标题和说明走后台翻译。

- Behance、Awwwards 用官方 RSS，在 worker 里抓（`collectors/design.py`）。两站网页对服务器出口返回 403；Behance RSS 不支持分类筛选，
  内容是全站精选。
- Dribbble 没有 RSS，要过人机校验，只有有头浏览器能通过，所以在 browser 容器里抓（`modules/browser/design.py`），只有标题、作者、点赞数和图。
- Awwwards 的作品图有防盗链（浏览器跨站加载返回 403），由 `/api/design/image` 转发，只放行 awwwards.com。
- 想加站点：新增一个 `design` 类订阅源，external_id 填 `behance` / `dribbble` / `awwwards`。

### 本机自动化

InfoHub 侧栏的「自动化」列出本机用户自定义的 systemd 定时器和 InfoHub 的日报、出片及自动发布开关。定时器开关同时修改当前运行状态和开机状态。已开始执行的任务继续运行，开关控制后续调度。

宿主机用 `~/.config/infohub/runner.env` 的现有机器口令启动 [infohub-local-automations.service](ops/systemd/infohub-local-automations.service)。在本机安装该单元并用 `systemctl --user enable --now infohub-local-automations.service` 启动。普通 API 令牌无法领取宿主机任务或回写运行结果。

### 给外部工具接入 InfoHub

管理员在「设置中心 → API 与令牌」为每个工具创建令牌，可选权限和 1–365 天的有效期。令牌只在创建时显示，随时可以撤销。调用时加请求头 `Authorization: Bearer <token>`。

| 用途 | 已开放的接口示例 |
| --- | --- |
| 查看当前令牌可用的接口 | `GET /api/integrations/api/catalog`、`GET /api/integrations/api/openapi.json` |
| 读分组和订阅 | `GET /api/folders`、`GET /api/folders/{folder_id}/feeds`、`GET /api/feeds/{feed_id}` |
| 读文章 | `GET /api/folders/{folder_id}/entries`、`GET /api/feeds/{feed_id}/entries`、`GET /api/entries/{entry_id}` |
| 记资料 | `POST /api/folders`、`POST /api/feeds`（`kind: "push"`）、`POST /api/feeds/{feed_id}/entries` |
| 提交和查看出片 | `POST /api/createhub/tasks`（传 `entry_id` 或 `report_date`）、`GET /api/createhub/tasks/{task_id}` |
| 提交视频发布 | `POST /api/desk/{task_id}/approve`（选择平台与账号，传 `publish: true`） |
| 提交知乎或 CSDN 图文 | `POST /api/articles`，在 `targets` 选择账号，`mode` 可设为 `draft` 或 `publish` |
| 读发布数据 | `GET /api/publish/log`、`GET /api/publishhub/jobs`、`GET /api/publishhub/metrics/overview` 和 `GET /api/publishhub/metrics/works` |
| 从本地媒体提交 PublishHub 任务 | `POST /api/publishhub/upload`（multipart 字段 `files`）、`POST /api/publishhub/jobs`（`media_paths` 用上传返回的路径，`targets` 指定 `platform`、`account_ref`） |
| 查看本机任务状态或开关任务 | `GET /api/automations`、`PUT /api/automations/{automation_id}`（传 `enabled`） |

例如，先创建一个外部推送订阅，再把记录写入它。相同 `external_id` 可以重试，服务端按订阅去重。

```bash
curl -sS "$INFOHUB_URL/api/feeds/123/entries" \
  -H "Authorization: Bearer $INFOHUB_API_TOKEN" \
  -H 'Content-Type: application/json' \
  --data '{"entries":[{"external_id":"meeting-2026-11-26","title":"项目记录","content_text":"今天确认了发布流程。"}]}'
```

### 手动添加搜索源

关键词搜索用的设置在「设置中心 → 信息采集 → 搜索采集」。

还有一种接法：不由服务器抓，外部程序往 `外部推送`（`push`）源推条目 ——
`POST /api/feeds/{id}/entries`，请求头带 `X-Push-Token`（`.env` 里的 `INFOHUB_PUSH_TOKEN`，
不设则这个接口关闭）。适合只能在有桌面的电脑上跑的采集器。

### 侧栏分组

分组是真实的行（`folders` 表），不是从订阅源的 folder 字段里推出来的集合 ——
推出来的分组没法排序、改名，也没法先建一个空的再往里拖。
拖订阅源换组、拖分组换顺序、改名、换图标、折叠都在侧栏里直接做。
删除分组默认把里面的源移到「未分组」而不是一起删：误删的代价应该是拖回来，
不是重新订阅一遍。

源、分组头、条目列表都能**右键**（滴答清单式菜单）：移到分组（二级菜单，可当场新建）、
设为常用（`feeds.is_favorite`，钉在侧栏「常用源」）、全部已读、痛点扫描、暂停、重命名、删除。
菜单内容统一在 `web/src/lib/menus.ts`，哪儿右键都是同一套动作。

列表顶部「全部已读」会处理当前来源、分组、收藏、雷达及搜索条件下的全部未读文章，
包含尚未加载的分页；勾选文章后，按钮只处理勾选项。列表显示匹配总数和未读数，搜索支持原文与译文。
列表内不再重复显示品类标题；搜索框随文章列表滚动收起，回到顶部或切换品类、筛选时重新显示。
阅读区支持原文、译文、双语对照；旧版或后台生成的部分译文可用「补全译文」翻译完整正文。
手机上点文章进入正文，用「列表」返回；左下角导航按钮打开订阅源。

国内热榜中的抖音与小红书遵循配置的 HTTP 代理，以支持容器里的 fake-IP DNS 网络。
小红书主接口不可用时会尝试 60s 项目公布的备用实例，正文注明实际来源。
热榜连接失败、限流和服务端临时错误会显示原因并在下一轮重试，不会因此自动停用订阅源。

添加订阅源会打开独立弹窗，可填写网址、名称和分组。默认自动识别 RSS / Atom；
没有 RSS 的网站可以使用「网页订阅」，收集列表中的文章链接或保存单页内容变化。
新增网站会立即安排首次抓取，之后按设置中的间隔更新。

文章阅读器会自动补抓原网页正文，支持通用正文提取、站点适配、结构化数据和浏览器渲染后备。
完整正文单独缓存，阅读、翻译、摘要、日报和创作素材使用同一份正文；抓取失败保留已有内容并显示原因。
后台默认预取每个网站来源最新 2 篇，历史文章打开时补抓。
开关在「设置中心 → 信息采集」，扩展方式与边界见 [网页抓取框架](docs/webpages.md)。

### 首页、来源类型、设置中心

- **首页**（`GET /api/home`）：顶栏切「概览 / 痛点推荐 / 渠道」，概览是卡片——今日抓取、
  已翻译、雷达命中、可用渠道、24 小时节奏、最新日报、雷达推荐、活跃来源、视频队列、随手翻一条。
  「今天」按日报时区零点算。
- **来源类型**在侧栏只占一行，点进去在顶栏切 RSS / Reddit / HN …；侧栏主体留给自己的分组。
- **设置中心**（侧栏 ⚙️、快捷键 `,`、CreateHub 侧栏）：左边模块（渠道与分组 / 信息采集 /
  内容处理 / 日报与出片 / 界面模块），顶上标签切子页。服务端设置项由
  `runtime_settings.EDITABLE` 定义，没被任何一页认领的会自动落进「其他」，不会凭空消失。
  「渠道与分组」里有全部源的表格：改分组、批量移组、常用、抓取、痛点扫描。
  「界面模块」（首页卡片、侧栏模块显隐、主题、阅读习惯）只存在当前浏览器。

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

按需全文翻译默认允许在免费服务不可用时使用已配置的 AI 默认模型，用量记入 AI 统计，
可在翻译设置关闭。后台批量任务不使用这个备用；主动选择 `ai` 服务才会让后台也使用模型。

### Behind a proxy

Set `INFOHUB_HTTP_PROXY` if the host needs one to reach Telegram or GitHub.
It is applied to every collector and to Telethon.

## Feed identifiers

| Kind | `external_id` | Example |
| --- | --- | --- |
| `rss` | feed URL | `https://news.ycombinator.com/rss` |
| `telegram` | chat id or @name | `-1001234567890`, `@durov` |
| `github_trending` | `language:window` | `` (all), `python:daily`, `rust:weekly` |
| `hackernews` | `front_page`, `story:N`, `search:"phrase"` or `ask:"phrase"` | `front_page`, `story:100`, `ask:"is there a tool"` |
| `twitter` | account handle, no `@` | `dotey`, `simonw` |
| `x_search` | X search query | `"is there a tool" -filter:links lang:en` |
| `xhs_search` | 小红书搜索词 | `有没有工具能` |
| `v2ex` | `node[:ask\|gig]` | `qna:ask`, `outsourcing`, `jobs:gig` |
| `epwk` | 任务大厅分类路径，`all` 为全部 | `all`, `qtkf`, `aigc` |
| `push` | any id; filled by `POST /api/feeds/{id}/entries` | `my-collector` |

### A note on X / Twitter

X has no free feed, and as of September 2026 no public bridge works either.
Measured from a proxied host: every surviving Nitter instance returns 403/429/502,
`twiiit.com` 403s, and `rsshub.app`'s twitter route is gone — Nitter itself was
served a cease-and-desist in August 2026 and its repository is archived.

Since 2026-10-10 the `twitter` and `x_search` kinds talk to x.com's own web API
directly (`backend/app/collectors/xweb.py`), logged in as one account through its
`auth_token` cookie (Settings → 需求雷达). Use a throwaway account. Without a
token, `twitter` feeds fall back to a bridge you configure in `twitter_bridge`,
using `{handle}` as the placeholder:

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

## 备份与升级

通用升级：bash scripts/upgrade.sh；备份恢复：python3 scripts/backup.py --help。
供应商单价在「AI 供应商」填写，成员新增「我的管线」「偏好与用量」入口。
