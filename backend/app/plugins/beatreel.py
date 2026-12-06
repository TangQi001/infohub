"""出片引擎（beatreel）：CreateHub 用的视频生成引擎，跑在宿主机或 engine 容器里（ops/create_runner.py）。"""
from . import Plugin

PLUGIN = Plugin(
    id="beatreel", name="出片引擎 beatreel", icon="🎬", level="admin",
    description="CreateHub 的视频生成引擎：引擎状态、模板与模型配置。引擎本身在宿主机或 engine 容器里运行。",
    requires=("host",),
    prefixes=("/api/workbench/engine",),
    settings=("engine", "engine"),
    default_enabled=False,
)
