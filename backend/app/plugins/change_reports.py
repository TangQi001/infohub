"""修改验收：自动修复流程每发一个版本，在运营日报里放一篇修改报告，主人逐个 issue 看效果、点验收（api/change_reports.py）。"""
from . import Action, Plugin

PLUGIN = Plugin(
    id="change_reports", name="修改验收", icon="✅",
    description="自动修复流程发版后的修改报告：在阅读器里看每个 issue 改了什么、去哪看效果，点验收或打回。",
    requires=("host",),
    router_modules=("app.api.change_reports",),
    prefixes=("/api/change-reports",),
    read_path="/api/change-reports",
    actions={
        "ingest": Action("POST", "/api/change-reports/ingest", "写入一个版本的修改报告：{release, url?, note?, items:[{issue, title, summary, understanding, verify, verify_url, url, commit}]}"),
        "act": Action("POST", "/api/change-reports/{review_id}/{action}", "对一条修改执行 accept / reject（要 note）/ undo"),
        "decisions": Action("GET", "/api/change-reports/decisions", "取已验收 / 已打回、还没同步回 GitHub 的"),
        "synced": Action("POST", "/api/change-reports/{review_id}/synced", "标记某条结论已同步回 GitHub"),
    },
    usage="自动修复流程发版并部署成功后 ingest；每轮开始取 decisions，验收的关 issue、打回的按 note 返工，处理完 synced。",
)
