"""Buddy 桥：让另一台服务器上的 Buddy 往 InfoHub 推文章、排视频（api/buddy.py + ops/buddy_bridge.py 反向隧道）。"""
from . import Plugin

PLUGIN = Plugin(
    id="buddy", name="Buddy 桥", icon="🤝",
    description="另一台服务器上的 Buddy 通过反向 SSH 隧道调用 InfoHub：投递文章、导入并排队视频（幂等回执）。",
    requires=("host", "external"),
    router_modules=("app.api.buddy",),
    prefixes=("/api/integrations/buddy",),
    default_enabled=False,
)
