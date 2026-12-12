# InfoHub 开发约定（给人和 AI Agent 看）

## 信息入口的原则：没有孤立的信息源，每个源都由模块产出

InfoHub 里阅读器看到的每一条内容，都必须来自一个**模块**。不允许出现「某个脚本直接往库里塞一个源 / 一批条目」这种孤立信息源。

- **模块是信息入口的唯一单位。** RSS、网站、GitHub Trending、Hacker News、Reddit、V2EX、X、Telegram 是模块；小红书、抖音这类平台采集是模块；运营日报、热点工具选题、修改验收这类由脚本生成的报告也是模块。
- **一个模块要说清三件事：**
  1. 它产出什么源：一个 `FeedKind`，或者 `push` 源加固定的 `external_id`（例如 `autofix:changes`）。
  2. 谁来抓 / 谁来写：
     - 公开源：`worker.COLLECTORS` 里的采集器（`backend/app/collectors/*.py`）；
     - 要登录的平台：`modules/browser`；
     - 脚本生成的报告：模块自己的 `services/<模块>.py` 里的 `ensure_feed()` + `ingest()`。
  3. 它的开关：一个插件清单。
- **报告类模块也照这个写**，照着 `services/tool_topics.py` 和 `services/change_reports.py` 抄：
  - `ensure_feed()` 建好或找到自己的 push 源，挂到主管理员名下（`tenancy.ensure_admin_subscription`），放进约定的分组（例如「运营日报」）。
  - `ingest()` 是写入的唯一入口。
  - 需要交互的，阅读器按作者认出条目，把正文换成模块自己的看板，组件在 `web/src/lib/extensions.ts` 里登记。
- **采集模块的抓取间隔登记在 `backend/app/collectors/schedule.py`。** 加一个采集模块 = 写采集器、在 `worker.COLLECTORS` 登记、在这张表加一行；设置项、worker 的定时任务、设置中心「抓取与提取 → 抓取频率」里的那一行都自动出现，不用到三处各改一遍。
- **数据插件只是数据通道，不是信息入口。** 外部脚本往数据插件推数据时，模块要把它同步成自己的 push 源里的文章（例如 `services/telegram_summary.py`），内容在分组里读，侧栏不再给它单独的入口（插件 `config.sidebar=false`）。
- **新增一种信息入口 = 新增一个模块**，不能在别的模块里顺手加一个源，也不能手工建一个 push 源让外部脚本往里推。现有的通用推送接口 `POST /api/feeds/{id}/entries` 只作为模块内部的写入通道，不作为新入口。

## 模块必须可插拔

- **插件清单。** 每个模块在 `backend/app/plugins/<id>.py` 导出一个 `PLUGIN = Plugin(...)`，写明接口前缀、后台任务、读接口和动作。清单会被自动发现，不用改 `main.py`。
- **关掉就消失。**
  - 后端：接口统一 404，`worker_jobs` 跳过，侧栏和 MCP 都看不到；不用重启。
  - 前端：组件经 `web/src/lib/extensions.ts` 的 `import.meta.glob` 取，删掉文件也能照常构建，入口自动隐藏。
  - 别处不要直接 `import` 模块的组件。
- **快速创建、快速上架。**
  - 模块要提供接口，一次调用就能建源、写数据，例如 `POST /api/feeds`（选 kind + external_id）、报告模块的 `POST /api/<模块>/ingest`。
  - 插件对外开放后，外部 Agent 能用 API 令牌 / MCP（`plugin_read`、`plugin_action`）调这些接口。
  - 同机的脚本可以走 `docker exec -i infohub-api-1 python -m app.services.<模块> <命令>`，不用发凭据。
  - 只有一个页面和数据的小工具，用「数据插件」（管理员在网页上建，`/api/plugins/{id}/items`），不要另起炉灶。
- **新模块的清单：**
  - 插件清单；
  - service（`ensure_feed` / `ingest`，或采集器）；
  - router（挂在插件的 `prefixes` 下）；
  - 测试（`backend/tests/test_<模块>.py`，用 sqlite 跑 service）；
  - 需要的话，`extensions.ts` 里登记前端组件。
  - 新表靠 `Base.metadata.create_all` 建；给已有表加列要写进 `db.py` 的补列逻辑。

## 已知要收拾的

- `POST /api/feeds` 允许用户直接建 `push` 类型的源，这种源没有归属模块，是孤立信息源的来路。以后改成只能由模块建。

## 自动修复与验收

- 本机的 Orca 定时任务「infohub issue 自动修复」每小时处理主人提的 issue：修复、推 master、打 `v*` 标签。
- 标签触发 `.github/workflows/release.yml`：CI、Release、本机自托管 runner 跑 `ops/deploy-release.sh` 部署。
- 部署成功后，流程把这个版本的修改写进「修改验收」模块（`services/change_reports.py`），「运营日报」里会出现一篇「修改报告 · vX.Y.Z」。
- 主人在报告里逐个 issue 点「验收」或「打回」。流程下一轮同步结论：验收的关 issue，打回的按意见返工。

## 提交前

- `python3 scripts/check-sensitive.py` 必须干净：不提交密钥、账号、个人绝对路径。个人配置放仓库外。
- 后端测试：`python -m unittest discover -s tests`。前端：`npx tsc --noEmit -p tsconfig.json`、`npx vite build`。
