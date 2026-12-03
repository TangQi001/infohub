"""CreateHub 的模块登记表（2026-10-10，docs/modules.md）。

整个平台按「素材收集 → 处理 → 视频制作 → 发布」四段排，外加一段「平台」（登录、宿主机助手）。
每个模块写清楚：干什么、跑在哪个进程里、替掉了原来的哪个外部项目、配置在设置中心的哪一页。
网页「设置 → 平台 → 模块」按这张表列出来，状态由 api/modules.py 现场查。

拆分的边界：模块之间只通过数据库（表）和 ops_requests 队列交互，不互相 import 对方的内部实现。
要把一个模块单独部署出去，搬走它的目录 + 它在 compose 里的服务 + 它用到的那几张表就行。
这张表只是数据，不 import 任何模块的代码——api 容器里没有 Chromium，也能把 browser 模块列出来。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

STAGES: dict[str, str] = {
    "collect": "① 素材收集",
    "process": "② 处理",
    "make": "③ 视频制作",
    "publish": "④ 发布",
    "platform": "平台",
}


@dataclass(frozen=True)
class ModuleInfo:
    id: str
    name: str
    stage: str
    desc: str
    # 跑在哪：api / worker / browser（compose 服务）、host（宿主机上的 systemd 单元）、beatreel（独立服务）。
    runs_in: tuple[str, ...]
    # 代码在哪（相对仓库根目录）。
    code: tuple[str, ...]
    # 自研替掉的外部项目（开源时写进 NOTICE 的那些另算）。
    replaces: str = ""
    # 设置中心里的位置：(模块 id, 标签页 id)。
    settings: tuple[str, str] | None = None
    # 用到的表。
    tables: tuple[str, ...] = field(default_factory=tuple)

    def out(self) -> dict:
        d = asdict(self)
        d["stage_label"] = STAGES.get(self.stage, self.stage)
        return d


REGISTRY: tuple[ModuleInfo, ...] = (
    # ---------------------------------------------------------------- 素材收集
    ModuleInfo(
        "collect.feeds", "信息源采集", "collect",
        "RSS、GitHub Trending、Hacker News、Reddit、V2EX、一品威客、Telegram、抖音热搜、小红书热榜：按频率定时抓，进阅读器。",
        ("worker",), ("backend/app/collectors/", "backend/app/worker.py"),
        settings=("collect", "collection"), tables=("feeds", "entries"),
    ),
    ModuleInfo(
        "collect.x", "X（推特）", "collect",
        "按账号拉时间线、按关键词搜帖子。用一个 X 账号的 auth_token 直接调 X 网页版接口（queryId 变了自己去网页版里找新的）。",
        ("worker",), ("backend/app/collectors/xweb.py", "backend/app/collectors/twitter.py", "backend/app/collectors/x_search.py"),
        replaces="RSSHub（X 桥接）", settings=("social", "accounts"), tables=("feeds", "entries"),
    ),
    ModuleInfo(
        "collect.social", "国内平台搜索", "collect",
        "小红书、抖音、B 站、快手按关键词搜笔记 / 视频：开平台自己的搜索页，读页面发出去的搜索请求的返回，不算签名。"
        "用标识叫 radar 的搜索号（B 站不登录也能搜）。",
        ("browser",), ("backend/app/modules/browser/search.py", "backend/app/modules/browser/collect.py"),
        replaces="xiaohongshu-mcp、MediaCrawler", settings=("social", "accounts"), tables=("feeds", "entries"),
    ),
    ModuleInfo(
        "collect.uploads", "上传素材", "collect",
        "网页上传图文素材包（Markdown / 文本 + 截图），每个用户只看得到自己的。",
        ("api",), ("backend/app/api/workbench.py",),
    ),
    # ---------------------------------------------------------------- 处理
    ModuleInfo(
        "process.ai", "AI 代理层", "process",
        "所有模型调用走 PydanticAI：供应商和 key 在后台填，按用户、按用途记用量。",
        ("api", "worker"), ("backend/app/services/agents/", "backend/app/services/llm.py"),
        replaces="pi agent", settings=("providers", "aiproviders"), tables=("ai_providers", "ai_usage"),
    ),
    ModuleInfo(
        "process.digest", "翻译、摘要、痛点、日报", "process",
        "抓回来的内容翻译、写摘要、给痛点打分，每天出一份日报。",
        ("worker",), ("backend/app/services/reports.py", "backend/app/services/agents/report.py"),
        settings=("process", "ai"), tables=("entries", "daily_reports"),
    ),
    # ---------------------------------------------------------------- 视频制作
    ModuleInfo(
        "make.pipelines", "视频管线", "make",
        "节点式管线：素材从哪来、怎么挑、出片、确认、发到哪。",
        ("worker",), ("backend/app/services/flows.py",), tables=("video_pipelines", "create_tasks"),
    ),
    ModuleInfo(
        "make.beatreel", "beatreel 出片引擎", "make",
        "写分镜或照现成稿出片：配音、画面、字幕、配乐。独立服务，maker 容器的出片助手把任务交给 engine 容器。",
        ("maker", "engine"), ("ops/create_runner.py", "github.com/TangQi001/beatreel"),
        replaces="tuoken、video-auto", settings=("models", "engine"), tables=("create_tasks",),
    ),
    ModuleInfo(
        "make.desk", "稿件台", "make",
        "出好的片子在这里看、改标题话题、通过、退回、重做；通过时选发到哪些平台的哪个号。",
        ("api",), ("backend/app/services/desk.py", "backend/app/api/desk.py"), tables=("create_tasks",),
    ),
    # ---------------------------------------------------------------- 发布
    ModuleInfo(
        "publish.sessions", "平台账号与登录态", "publish",
        "每个用户自己的平台账号：网页上扫码登录，登录态加密存库，定期查还在不在。",
        ("browser",), ("backend/app/modules/browser/",),
        replaces="social-auto-upload（登录）", settings=("publish", "accounts"), tables=("social_accounts",),
    ),
    ModuleInfo(
        "publish.video", "视频发布", "publish",
        "抖音、快手、小红书、B 站：按时间窗、间隔、每天上限从发布队列里发，每次尝试都记账。",
        ("browser",), ("backend/app/modules/publish/",),
        replaces="social-auto-upload（上传）、tuoken 分发器", settings=("publish", "queue"),
        tables=("create_tasks", "publish_log"),
    ),
    ModuleInfo(
        "publish.articles", "图文发布", "publish",
        "知乎、CSDN：存草稿或直接发。",
        ("browser",), ("backend/app/modules/publish/articles/",),
        settings=("publish", "articles"), tables=("article_posts",),
    ),
    # ---------------------------------------------------------------- 平台
    ModuleInfo(
        "platform.auth", "多用户", "platform",
        "管理员和成员：成员只看得到、动得了自己的素材、稿件和账号，出片有每日额度。",
        ("api",), ("backend/app/services/auth.py", "backend/app/api/auth.py"), tables=("users", "user_sessions"),
    ),
    ModuleInfo(
        "platform.ops", "引擎助手", "platform",
        "从 ops 队列处理 beatreel 配置、状态和出片暂停开关。",
        ("maker",), ("ops/ops_runner.py",), tables=("ops_requests",),
    ),
)


def all_modules() -> list[dict]:
    return [m.out() for m in REGISTRY]
