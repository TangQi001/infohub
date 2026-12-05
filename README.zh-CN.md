# InfoHub

[English](README.md) · 许可证：[AGPL-3.0](LICENSE)

自托管的阅读与内容工作台。InfoHub 把你常看的东西收进一条时间线：RSS/Atom、Telegram 频道、GitHub Trending、Hacker News、Reddit、V2EX、X、国内热榜；可选 AI 摘要、免费翻译、每日日报和痛点雷达。阅读器之上是 **CreateHub**：上传素材、用节点搭视频管线、在稿件台审核，再通过无头浏览器发到抖音、快手、小红书、B 站、知乎和 CSDN。

界面是简体中文。

多用户：所有人都要登录，第一次启动时自动建管理员；普通成员只看得到自己的订阅、素材、稿件和平台账号。

## 快速开始

需要一台装了 Docker 和 Compose v2 插件的 Linux 机器。

```bash
git clone https://github.com/<you>/infohub.git && cd infohub
./scripts/install.sh            # 要扫码登录和发布就加 --browser，见下文
```

`install.sh` 会从 `.env.example` 生成 `.env`，随机生成数据库密码、机器口令、登录态加密钥匙和管理员密码，建资产目录，构建镜像并等网页起来。再跑一次是安全的：只补没填的。

想手动来：

```bash
cp .env.example .env
# 至少填 POSTGRES_PASSWORD
docker compose up -d --build
```

打开 <http://localhost:8099>（端口是 `INFOHUB_PORT`）。

### 第一次登录

- 用户名：`INFOHUB_ADMIN_USER`（默认 `admin`）。
- 密码：`.env` 里的 `INFOHUB_ADMIN_PASSWORD`。留空的话，第一次启动会随机生成一个，写进 `$INFOHUB_STORE/app/initial-admin-password.txt`（`api` 日志里也有一行）。登录后改掉，再删掉这个文件。

### 注册

默认**关闭**自助注册：只有管理员能建号（👤 → 用户管理）。在「设置 → 注册与会员 → 注册方式」里可以改成 `open`（任何人）、`invite`（邀请码或有效兑换码）或 `closed`。

### 可选组件

| profile | 加了什么 | 怎么开 |
| --- | --- | --- |
| `browser` | Chromium 容器：扫码登录、加密登录态保险箱、发布视频和图文、Dribbble 抓取、国内平台关键词搜索 | `./scripts/install.sh --browser`，或在 `.env` 里写 `COMPOSE_PROFILES=browser` |

不开 `browser` 时，扫码登录和发布队列会一直排队，其他功能不受影响。

出片需要外部的渲染引擎，不在这个仓库里。没有引擎时视频任务会一直排队；上传、管线、稿件台和已有成片的发布照常可用。

### 国内镜像

镜像默认从官方的 Debian、PyPI、npm 源构建。在国内构建前，在 `.env` 里加：

```bash
INFOHUB_APT_MIRROR=mirrors.aliyun.com
INFOHUB_PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
INFOHUB_NPM_REGISTRY=https://registry.npmmirror.com
```

它们作为构建参数（`APT_MIRROR`、`PIP_INDEX_URL`、`NPM_REGISTRY`）传进 Dockerfile，留空就是官方源。

## 配置

全部在 `.env` 里，`.env.example` 逐项有说明。常用的几项：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `INFOHUB_STORE` | `./store` | 资产目录：数据库、上传、成片、保险箱钥匙。备份它 |
| `INFOHUB_PORT` | `8099` | 网页端口 |
| `POSTGRES_PASSWORD` | 无 | 必填，`install.sh` 会生成 |
| `TZ` | `Asia/Shanghai` | 「一天」按哪个时区算（日报、额度） |
| `COMPOSE_PROFILES` | 空 | 可选服务，例如 `browser` |
| `INFOHUB_COOKIE_SECURE` | `false` | 站点走 HTTPS 后打开 |
| `INFOHUB_SECRET_KEY` | 自动生成 | 登录态保险箱和已存密钥的加密钥匙 |
| `INFOHUB_HTTP_PROXY` | 空 | 采集用的出站代理，例如 `http://host.docker.internal:7890` |

大部分运行时选项（AI 供应商、抓取频率、翻译、日报钟点、发布时间窗）在设置中心（快捷键 `,`）里改，存在数据库，不在 `.env`。

## 功能

- **阅读器**：分组、拖拽、右键菜单、未读 / 收藏、原文 / 译文 / 双语对照、只给摘要的网站自动补抓全文；每个源都另外输出一份 RSS：`/api/feeds/{id}/rss.xml`。
- **AI**（可选）：在「设置 → AI 供应商」登记任意 OpenAI 兼容网关，再按功能选模型。摘要、AI 页面、每日日报（可下载 PDF）、痛点打分都走 PydanticAI，按用户、按用途记用量。
- **翻译**：`google` 免 key；`libre` 指向自建 LibreTranslate；`ai` 用你配置的模型。
- **Telegram**：在 `.env` 填 `api_id` / `api_hash`，设 `INFOHUB_TELEGRAM_ENABLED=true`，用 `docker compose run --rm worker python -m app.tg_login` 登录一次，再在网页里把频道加成订阅源。
- **X**：`twitter` 和 `x_search` 用一个账号的 `auth_token` 直连 x.com 网页版接口（务必用小号），或者退回到你配置的桥接（自建 RSSHub / Nitter）。
- **CreateHub**：素材上传、节点式视频管线、稿件台、带时间窗和每日上限的发布队列、知乎和 CSDN 图文发布。
- **接口与 MCP**：在「设置 → API 与令牌」建带权限和有效期的令牌，请求头带 `Authorization: Bearer <token>`。`GET /api/integrations/api/catalog` 和 `/openapi.json` 列出令牌能调的接口，`/api/mcp` 用 MCP 暴露同一批工具。

## 运维

```bash
git pull && bash scripts/upgrade.sh   # 重新构建并重启，保留 .env 和资产
python3 scripts/backup.py --help      # 备份 / 校验 / 恢复资产目录
```

安卓 App（带下载和自动更新的 WebView 外壳）见 [android/](android/README.md)。

## 开发

```bash
cd backend && python -m unittest discover -s tests   # 不联网、不要数据库
cd web && npm ci && npx tsc --noEmit && npx vite build
```

贡献方式见 [CONTRIBUTING.md](CONTRIBUTING.md)，安全问题见 [SECURITY.md](SECURITY.md)。

## 许可证

GNU Affero General Public License v3.0。把修改后的版本作为网络服务提供时，需要向这项服务的用户提供对应源码。第三方声明见 `web/public/third-party-notices.txt` 和 `backend/app/modules/publish/NOTICE.md`。

<!-- oss:private-begin -->
## 本人部署（不进公开版）

公开版和本地私有仓库的区别、导出方法见 [oss/README.md](oss/README.md)。本机部署在公开默认值之外还要：

- `.env` 里：`COMPOSE_PROFILES=browser,engine`，以及上面「国内镜像」那三行。
- 出片引擎：`bash scripts/install.sh --engine` 拉 beatreel 源码并起 `engine` / `maker`；或者像本机这样用 `ops/systemd/` 的宿主机单元（`bash ops/install-units.sh`）。
- 需求雷达：生成器在 `ops/demand_radar.py`，宿主机要有已登录的 Codex CLI 和 `~/.config/infohub/runner.env` 机器口令；`systemctl --user enable --now infohub-demand-radar.timer`。
- 本机自动化：`infohub-local-automations.service`（`ops/local_automations.py`）把宿主机的 systemd 定时器列到网页「自动化」里。
- 外部 PublishHub、WorkBuddy 桥、工具选题都是可选模块：后端在 `main.py` 按名字加载，前端经 `web/src/lib/extensions.ts` 取，文件不在就不显示。
- 安卓默认服务器地址写在 `android/app/build.gradle.kts` 的私有标记段里（也可以放 `android/local.properties` 的 `infohub.serverUrl`）。
<!-- oss:private-end -->
