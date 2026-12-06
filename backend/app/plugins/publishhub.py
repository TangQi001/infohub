"""PublishHub：接一个外部的多平台发布服务（INFOHUB_PUBLISHHUB_URL），在 InfoHub 里看账号、发作品、看数据。"""
from . import Plugin

PLUGIN = Plugin(
    id="publishhub", name="PublishHub 发布中台", icon="🚀", level="admin",
    description="把外部 PublishHub 服务接进来：一个工作区里管理多平台账号、发布任务和作品数据，每天出一份发布日报。",
    requires=("external",),
    router_modules=("app.api.publishhub",),
    prefixes=("/api/publishhub",),
    worker_jobs=("publishhub_report",),
    page="publishhub",
    read_path="/api/publishhub/reports",
    default_enabled=False,
)
