"""需求雷达：从公开讨论（Hacker News 的 Ask HN）里归纳需求与机会，每天一份（api/demand_radar.py）。

2026-12-06 起在 worker 里直接采集、用 run_agent 生成：模型可选站点模型，也可选「外部 Agent」
（自己机器上的 Codex / Claude Code），不再依赖站长主机上的 codex。
"""
from . import Action, Plugin

PLUGIN = Plugin(
    id="demand_radar", name="需求雷达", icon="🎯",
    description="从 Hacker News 的公开讨论里归纳需求与产品机会，每天一份，每条带原帖出处。",
    requires=("ai",),
    router_modules=("app.api.demand_radar",),
    prefixes=("/api/demand-radar",),
    worker_jobs=("demand_radar",),
    page="demand-radar",
    settings=("plugins", "demand_radar"),
    read_path="/api/demand-radar",
    actions={"generate": Action("POST", "/api/demand-radar/generate", "立即生成一份新的需求雷达")},
    usage="plugin_read 返回最新一份需求雷达（每条机会带受众、需求、验证方法和来源链接）。",
)
