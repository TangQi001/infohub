"""每日日报：AI 每天把前一天的内容整理成一份日报（services/reports.py + agents/report.py）。"""
from . import Action, Plugin

PLUGIN = Plugin(
    id="daily_report", name="每日日报", icon="📰",
    description="AI 每天把前一天的内容整理成一份日报，可导出 PDF。",
    requires=("ai",),
    prefixes=("/api/reports",),
    worker_jobs=("report", "report_write"),
    page="report",
    settings=("creative", "report"),
    read_path="/api/reports",
    actions={"generate": Action("POST", "/api/reports/{day}/generate", "重新生成某天（YYYY-MM-DD）的日报")},
    usage="plugin_read 列出最近的日报；GET /api/reports/{day} 读某一天全文。",
)
