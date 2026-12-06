"""自动化：看和开关 InfoHub 自己的定时任务，以及宿主机上的 systemd 定时器（api/automations.py）。

宿主机那一半要在宿主机上跑 ops/local_automations.py（它上报定时器清单、执行开关），没有它只显示站内任务。
"""
from . import Action, Plugin

PLUGIN = Plugin(
    id="automations", name="自动化", icon="⏱",
    description="集中查看和开关定时任务：站内的日报、自动出片、自动发布，以及宿主机上的 systemd 定时器。",
    requires=("host",),
    router_modules=("app.api.automations",),
    prefixes=("/api/automations",),
    page="automations",
    read_path="/api/automations",
    actions={"toggle": Action("PUT", "/api/automations/{automation_id}", "开关一个任务：body {\"enabled\": true|false}")},
    default_enabled=False,
    usage="plugin_read 列出所有任务和开关状态；plugin_action toggle 开关某个任务。",
)
