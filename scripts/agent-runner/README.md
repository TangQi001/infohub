# 外部 Agent 执行器 / External agent runner

InfoHub 的 AI 功能（摘要、日报、分组日报、痛点、需求雷达、分镜……）除了用站点配置的 OpenAI 兼容接口，还可以交给**你自己电脑上的 Codex CLI 或 Claude Code**来做，用的是你自己的套餐。

InfoHub 只提供接口：发任务、收结果。这个脚本在你的机器上后台运行，按下面的循环工作：

1. 长轮询 `GET /api/ai/jobs/next` 领一个任务。
2. 调本机的 `codex exec` 或 `claude -p`。
3. 把答案 `POST /api/ai/jobs/{id}/result` 交回。

CLI 的登录和额度都留在你的机器上。

## 两种用法

| 谁 | 在哪里选 | 跑哪些任务 |
|---|---|---|
| 任何用户 | 设置 → AI 供应商 → 外部 Agent → 「AI 后端：我自己的 Agent」 | 你自己触发的 AI（摘要、分组日报、流水线 AI 节点、分镜……），不占站点的每日 AI 次数 |
| 管理员 | AI 供应商里加一个「外部 Agent」类型的供应商（模型 `codex` / `claude` / `any`），再在各功能的模型下拉里选它 | 全站任务（日报、自动翻译、痛点打分、需求雷达……），只有管理员的执行器能领 |

## 安装

```bash
# 1. 网页上生成令牌：设置 → AI 供应商 → 外部 Agent → 生成执行器令牌（只有 ai_worker 权限）
# 2. 本机（需要 Python 3.9+，已装好并登录 codex 或 claude）
mkdir -p ~/.config/infohub
printf 'INFOHUB_URL=https://your-infohub.example.com\nINFOHUB_AGENT_TOKEN=ih_api_...\n' > ~/.config/infohub/agent.env
chmod 600 ~/.config/infohub/agent.env
python3 scripts/agent-runner/infohub_agent.py --kinds codex,claude
```

想让它常驻，见 `infohub-agent.service`（systemd 用户服务）。

常用参数：

- `--kinds codex,claude`：用哪些 CLI，默认本机装了哪个用哪个。
- `--concurrency 2`：同时跑几个任务。
- `--codex-model` / `--claude-model`：指定模型。
- `--once`：只做一个任务就退出。

## 也可以用 MCP

已经在用 Claude Code / Codex 连着 InfoHub 的 MCP（`/api/mcp`）？工具列表里有 `ai_jobs_next` 和 `ai_job_submit`，让会话直接领任务、交结果。令牌需要 `ai_worker` 或 `full` 权限。

## 协议

| 接口 | 说明 |
|---|---|
| `GET /api/ai/jobs/next?wait=25&kinds=codex,claude&runner=名字` | 领任务。204 = 暂时没有，200 = 任务 `{id, purpose, kind, instructions, prompt, output_schema, lease_seconds}`。每次调用也是心跳：90 秒内没调用过就算离线，InfoHub 会立刻报「外部 Agent 不在线」，不会傻等 |
| `POST /api/ai/jobs/{id}/result` | `{"text": "..."}` 或 `{"output": {...}}`。有 `output_schema` 的任务要回符合它的 JSON；不合格时 InfoHub 会带着错误再发一个任务 |
| `POST /api/ai/jobs/{id}/fail` | `{"error": "..."}` |
| `POST /api/ai/jobs/{id}/lease` | 续租。领走 10 分钟内没交也没续租，任务会放回去给别的执行器 |

---

**English.** Any InfoHub AI feature can be served by your own Codex CLI or Claude Code subscription instead of the site's API keys. Generate an `ai_worker` token under Settings → AI providers → External agent, then run `INFOHUB_URL=… INFOHUB_AGENT_TOKEN=… python3 infohub_agent.py`. The script is stdlib-only. It long-polls `/api/ai/jobs/next`, runs `codex exec` or `claude -p` locally, and posts the answer back. Users route their own AI calls by choosing "my own agent". Admins can add a provider of type "external" so that site-wide jobs go to admin runners.
