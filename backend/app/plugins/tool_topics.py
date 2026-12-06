"""工具选题：外部选题工具每天提出热点工具选题，在运营日报里挑、挑中后由宿主机定时生成（api/tool_topics.py）。"""
from . import Action, Plugin

PLUGIN = Plugin(
    id="tool_topics", name="工具选题", icon="🛠",
    description="外部选题工具（经 docker exec 写入）每天提的热点工具选题：在阅读器里挑选、跳过、看生成结果。",
    requires=("host",),
    router_modules=("app.api.tool_topics",),
    prefixes=("/api/tool-topics",),
    read_path="/api/tool-topics",
    actions={"act": Action("POST", "/api/tool-topics/{topic_id}/{action}", "对一个选题执行 select / skip / reset")},
    default_enabled=False,
)
