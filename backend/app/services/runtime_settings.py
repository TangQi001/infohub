"""Runtime settings: database values layered over the environment.

`config.Settings` stays the source of defaults (and the only thing that exists
before the database does). Anything listed in EDITABLE can be overridden at
runtime from the settings page, which writes to the `app_settings` table.

Reads are cached because collectors ask for these on every item; any write
clears the cache. The cache is per-process, so the api and worker containers
converge within CACHE_TTL of each other rather than instantly -- fine for
settings, and it avoids a database round trip per translated paragraph.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings as env
from ..models import AppSetting
from .secret_values import protect, reveal
from .vault import VaultError

logger = logging.getLogger(__name__)

CACHE_TTL = 15.0

Kind = Literal["str", "int", "bool", "secret", "choice"]


@dataclass(frozen=True, slots=True)
class Field:
    key: str
    kind: Kind
    default: Any
    group: str
    label: str
    choices: tuple[str, ...] = ()
    help: str = ""


# 「供应商名/模型名」这类设置的下拉选项不写死：describe() 按「AI 供应商」表现算（M4，2026-10-09）。
# 这里只放一个兜底，表还空着的时候页面上至少有当前值和它。
MODEL_CHOICES: tuple[str, ...] = ()
# 日报写稿模型的默认值：新装留空，到「AI 供应商」里登记后再选。
DEFAULT_REPORT_MODEL = ""
# 下拉选项从 ai_providers 来的那几项。
PROVIDER_MODEL_KEYS = ("model_infohub_report", "model_createhub_storyboard", "ai_model", "pain_model", "translate_model", "ai_page_model", "agent_model", "demand_radar_model")

EDITABLE: tuple[Field, ...] = (
    # -- translation --------------------------------------------------------
    Field("translate_provider", "choice", env.translate_provider, "translation",
          "翻译服务", ("google", "libre", "ai", "none"),
          "google 免费且无需密钥；libre 连接自建服务；ai 使用已配置的默认模型（包括后台批量翻译）；none 关闭翻译。"),
    Field("translate_ai_fallback", "bool", True, "translation",
          "全文翻译使用 AI 备用", (),
          "仅在阅读时免费翻译不可用且已配置模型时启用，用量计入 AI 统计。后台批量翻译不使用此备用。"),
    Field("translate_model", "choice", "", "translation", "AI 翻译模型", MODEL_CHOICES,
          "选择 AI 翻译或启用 AI 备用时使用；留空跟随默认模型。"),
    Field("translate_reasoning_effort", "choice", "", "translation", "翻译思考强度",
          ("", "minimal", "low", "medium", "high", "max", "xhigh"), "留空跟随默认思考强度，按所选模型支持的档位设置。"),
    Field("translate_target_lang", "str", env.translate_target_lang, "translation",
          "默认翻译语言", (), "BCP-47 语言代码，例如 zh-CN、ja、en。"),
    Field("translate_url", "str", env.translate_url, "translation",
          "LibreTranslate 地址", (), "仅在翻译服务选 libre 时使用。"),
    Field("auto_translate_enabled", "bool", True, "translation",
          "自动翻译新内容", (),
          "抓到内容后自动翻译成中英双版本，不用等你点。已是目标语言的会跳过。"),
    Field("auto_translate_batch", "int", 40, "translation",
          "每轮翻译条数", (), "每 2 分钟一轮。调大补历史积压更快，但更容易被接口限流。"),
    Field("auto_translate_max_chars", "int", 4000, "translation",
          "正文翻译长度上限", (), "超长文章只翻前这么多字符，避免单篇消耗过大。"),

    # -- ai -----------------------------------------------------------------
    # 模型一律写成「供应商名/模型名」，地址和 key 在「AI 供应商」里（M4，2026-10-10）。
    # 每个功能可以挂自己的模型：便宜的给逐条打分，强的写日报。
    Field("ai_enabled", "bool", env.ai_enabled, "ai", "启用 AI 摘要"),
    Field("ai_model", "choice", "", "ai", "默认模型", MODEL_CHOICES,
          "摘要、AI 挑选、写文章、挑号没单独设模型时都用它。下拉里是「AI 供应商」里登记的模型。"),
    Field("ai_settings_migrated", "bool", False, "ai", "老 AI 通路设置已迁移", (),
          "内部标记：原来单独的 API 地址和密钥已经迁成「AI 供应商」里的一家。一般不用动。"),
    Field("ai_reasoning_effort", "choice", "max", "ai", "思考强度",
          ("", "minimal", "low", "medium", "high", "max", "xhigh"),
          "传给 [OI] 兼容网关的 reasoning_effort。deepseek-v4.1-flash 一类思考型模型支持 "
          "minimal/low/medium/high/max/xhigh，默认 high；留空则不传。"),

    Field("ai_page_enabled", "bool", True, "ai_page", "启用 AI 页面版", (),
          "把原始信息整理为中文阅读页，保留来源和关键事实；原文、译文仍可随时切换。"),
    Field("ai_page_model", "choice", "", "ai_page", "页面转写模型", MODEL_CHOICES,
          "自动转写与手动生成共用此模型；留空跟随默认模型。"),
    Field("ai_page_reasoning_effort", "choice", "", "ai_page", "页面转写思考强度",
          ("", "minimal", "low", "medium", "high", "max", "xhigh"), "留空跟随默认思考强度。"),
    Field("ai_page_default_view", "bool", True, "ai_page", "默认查看 AI 页面版", (),
          "打开已启用转写的信息源时优先显示 AI 页面；尚未生成会在后台生成，可随时切回原文。"),
    Field("ai_page_batch", "int", 2, "ai_page", "每轮自动转写条数", (),
          "后台每分钟检查，只预处理各信息源最新两条；历史内容在打开时生成。"),
    Field("ai_page_prompt", "str", "", "ai_page", "页面展示要求", (),
          "例如：先解释这是什么，再列主要亮点、关键数据、适合谁和来源链接。每个信息源还可单独补充要求。"),

    # -- pain radar ---------------------------------------------------------
    Field("pain_enabled", "bool", False, "pain", "启用痛点打分", (),
          "只对勾了「痛点扫描」的源生效，不会去扫整条时间线。"),
    Field("pain_model", "choice", "", "pain", "打分模型", MODEL_CHOICES,
          "留空则用默认模型。这一步调用量最大，适合挂便宜的模型。"),
    Field("pain_reasoning_effort", "choice", "", "pain", "打分思考强度",
          ("", "minimal", "low", "medium", "high", "max", "xhigh"), "留空跟随默认思考强度。"),
    Field("pain_interval_minutes", "int", 10, "pain", "打分轮次间隔（分钟）"),
    Field("pain_batch", "int", 6, "pain", "每次请求几条", (),
          "一次塞太多，模型容易漏条或串号；漏掉的会被记为「未返回判定」。"),
    Field("pain_limit", "int", 30, "pain", "每轮最多处理条数"),
    Field("pain_min_score", "int", 45, "pain", "雷达显示分数下限", (),
          "痛点雷达里只显示不低于这个分的条目。0-100。"),

    # -- daily report -------------------------------------------------------
    Field("report_enabled", "bool", True, "report", "启用每日日报"),
    Field("report_hour", "int", 8, "report", "生成时刻（几点）", (),
          "按下面的时区算。到点后一分钟内为「前一天」排一个生成任务，生成本身还要几分钟；"
          "日报一出来，就按「CreateHub 视频」里的开关自动出片。"),
    Field("report_timezone", "str", "Asia/Shanghai", "report", "日报时区", (),
          "决定「一天」从几点到几点。服务器时钟是 UTC，这里不填对会整体偏 8 小时。"),
    Field("report_retention_days", "int", 120, "report", "日报保留天数", (), "填 0 表示永久保留。"),

    # -- createhub ----------------------------------------------------------
    # 视频线的开关。每一个都是系统总览页上的一条「连线」：关掉就是把两个模块断开，
    # 不用改代码，也不用去动 systemd 单元。
    Field("createhub_line_material", "bool", True, "createhub", "素材视频这条线（总开关）", (),
          "产线流程图上「素材视频」那一行的开关：关掉后，收藏不再自动排、日报里也不再自动挑选题。"
          "你在阅读器里点「🎬 做成视频」、在视频页里手动搜一篇，不受它管。"),
    Field("createhub_daily_auto", "bool", True, "createhub", "日报生成后自动出日报片", (),
          "日报一生成完就排一条日报视频。关掉后日报照常生成，视频要在 CreateHub 里手动排。"),
    # 2026-10-24：出片后直接进发布队列（以前只有管线快照能带 auto_upload，
    # 日报/收藏/自动挑选这些老来路排的任务永远停在「待确认」，堆了 44 条没人点）。
    Field("createhub_auto_upload", "bool", False, "createhub", "出片后自动发布（跳过人工确认）", (),
          "打开后，片子一出好就直接进发布队列，不用在稿件台点「通过」。"
          "发布节奏、时间窗、测试模式（仅自己可见）都照「设置 → 发布」里的来。"
          "管线里确认节点选「人工」的不受影响，照旧等你看片。"),
    Field("createhub_material_on_star", "bool", True, "createhub", "收藏的文章自动出片", (),
          "在阅读器里点 ★ 收藏的文章自动进素材队列。"),
    Field("createhub_autoselect_enabled", "bool", True, "createhub", "从日报里自动挑选题出片", (),
          "不用收藏：日报生成后，按日报里的排序自动挑几条单独做成视频。"
          "写稿时 pi 还会按写作规范再判一次，撑不起一条片子的会自动退回。"),
    Field("createhub_autoselect_per_day", "int", 2, "createhub", "每份日报自动挑几条", (),
          "一条片子在服务器上要跑四五十分钟，而且同一时间只出一条，挑多了会排到第二天。"),
    Field("createhub_autoselect_exclude", "str", "", "createhub", "自动挑选时排除的关键词", (),
          "逗号分隔。标题、来源或日报点评里出现任何一个就跳过，例如：招聘,融资,抽奖。"),
    Field("createhub_beatreel_template", "str", "auto", "createhub", "beatreel 模板", (),
          "填 auto 让 AI 按素材挑结构、画风和配乐；也可以填一个模板 id（工作台「出片引擎」页有列表）。"),
    Field("createhub_beatreel_aspect", "choice", "", "createhub", "beatreel 画面方向", ("", "9:16", "16:9"),
          "留空让模板或 AI 决定；教程截图多是横屏，想让截图大一点可以选 16:9。"),
    Field("createhub_account_route", "choice", "default", "createhub", "自动发布时怎么挑账号", ("default", "ai"),
          "default：每个平台用默认号（账号设了只收某几类内容的，先按内容类型筛）。"
          "ai：一个平台有几个号都对得上时，让 AI 按每个号的定位挑。稿件台手动选的号不受这个影响。"),
    # 2026-10-09：图文发布（知乎、CSDN…，services/articles + api/articles.py）。
    Field("article_publish_mode", "choice", "draft", "articles", "图文发布方式", ("draft", "publish"),
          "draft：只存成平台上的草稿，要你自己点发布（默认，文章一旦公开不好撤回）；"
          "publish：直接公开发布。网页上手动发一篇、管线里的图文发布节点都可以单次覆盖这个设置。"),
    Field("article_default_tags", "str", "", "articles", "默认标签", (),
          "文章没自带标签时用这几个，逗号分隔（最多 5 个）。知乎发布需要话题、CSDN 发布需要标签，"
          "没有标签的文章在「直接发布」时会停在草稿。"),
    # -- publish（M7 发布模块，2026-10-10；browser 容器里的发布队列读这些）----------
    Field("publish_enabled", "bool", False, "publish", "发布队列开关", (),
          "打开后，稿件台里「通过并排进发布队列」的片子会按下面的节奏真的发到平台上。发出去就收不回："
          "第一次建议先打开「测试模式：仅自己可见」，看一条没问题再关掉测试模式。"),
    Field("publish_private", "bool", True, "publish", "测试模式：仅自己可见", (),
          "打开时所有视频都按「仅自己可见」发（抖音、B站支持；快手、小红书没有这个选项，测试模式下不往这两家发）。"),
    Field("publish_window", "str", "07:00-23:00", "publish", "发布时间窗（北京时间）", (),
          "只在这个时间段里发，例如 07:00-23:00。"),
    Field("publish_min_gap_minutes", "int", 30, "publish", "同一个号两次发布至少间隔（分钟）"),
    Field("publish_daily_cap", "int", 3, "publish", "每个号每天最多发几条", (),
          "按尝试次数算（失败的也算），防止一直重试把号打出问题。"),
    Field("publish_stale_days", "int", 3, "publish", "排队超过几天就不再自动发", (),
          "通过后排队太久还没发出去的（比如发布队列一直关着），过期退回「已通过」，要发再点一次。0 = 不过期。"),
    Field("publish_headless", "bool", False, "publish", "无头上传", (),
          "默认用有界面的浏览器（在容器里的虚拟屏上）上传，平台更认；内存紧时可以试试无头。"),
    Field("publish_bilibili_tid", "int", 231, "publish", "B 站投稿分区（tid）", (),
          "231 = 科技 · 计算机技术，230 = 软件应用，201 = 知识 · 科学科普。"),
    Field("publish_bilibili_line", "choice", "bda2", "publish", "B 站上传线路",
          ("", "bda2", "tx", "txa", "alia", "bldsa"),
          "biliup 往哪条 CDN 线传。留空 = 让它自己测速挑；2026-10-10 它挑中的 bldsa 证书过期、直接失败，所以默认写死 bda2。"),
    # 账号连接（2026-12-05）：browser 容器定时查登录还有没有效、同时开几个远程登录。
    Field("account_check_hours", "int", 12, "publish", "账号登录定时检查间隔（小时）", (),
          "超过这么久没检查的已登录账号，会在后台逐个重新检查一次（错开进行）。0 = 不定时检查。"),
    Field("login_concurrency", "int", 3, "publish", "同时进行的远程登录上限", (),
          "每个远程登录都开一个浏览器；超过上限的排队，弹窗里显示排第几。"),
    # 稿件台「通过」时默认勾上哪些平台（键名沿用老上传线的，库里存的值不用迁）。
    Field("createhub_upload_douyin", "bool", True, "publish", "默认发抖音", (),
          "稿件台点「通过」时默认勾上的平台；每条稿件通过时还能再改。管线里的发布节点有自己的平台列表。"),
    Field("createhub_upload_bilibili", "bool", True, "publish", "默认发 B 站"),
    Field("createhub_upload_kuaishou", "bool", True, "publish", "默认发快手"),
    Field("createhub_upload_xiaohongshu", "bool", False, "publish", "默认发小红书", (),
          "小红书发布常要短信或扫码验证，默认不勾。"),
    # 2026-10-05：五条写死的自动线迁移成节点式视频管线（services/flows_migrate.py）。
    # worker 第一次起来时迁一次、把它置 true；之后不再迁。手动改回 false 会再迁一次——
    # 已经有同名默认管线的会跳过，不会重复建。
    # M6（2026-10-09）：稿件台从 factory 目录搬进数据库。worker 第一次起来时把老条目抄进 create_tasks，然后置 true。
    Field("createhub_desk_migrated", "bool", False, "createhub", "稿件台已迁进数据库", (),
          "内部标记：老的内容工厂目录（3-待确认 / 4-待发布 / 5-已发布）已经按 slug 抄进任务表。一般不用动。"),
    Field("createhub_flows_migrated", "bool", False, "createhub", "自动出片已迁移成视频管线", (),
          "内部标记：五条自动线（日报片、日报挑选题、收藏出片、教程片、文件夹管线）已经迁成视频管线，"
          "旧开关已关掉。一般不用动。"),

    # -- models -------------------------------------------------------------
    # 产线上调模型的几处。值写成 provider/model。
    #
    # 键名和 models.yaml 里的渠道名是**一一对应的**：`model_` + 渠道名（横杠换下划线）。
    # 宿主机上的工作台助手（ops_runner.py）每分钟按这个约定把值写回 models.yaml，再渲染成
    # systemd 读的 models.env（这套 2026-10-10 删了：模型全走「AI 供应商」，网页上改就生效）。所以改模型在网页上改就行，
    # 不用 ssh 上去改文件；下一次跑的那个单元就用新值。
    Field("model_infohub_report", "choice", DEFAULT_REPORT_MODEL, "models",
          "日报写稿模型", MODEL_CHOICES,
          "每天把前一天的信息源汇总成日报。改完下一份日报生效。"
          "写成「供应商名/模型名」，下拉里是「AI 供应商」里登记的模型。"),
    Field("model_createhub_storyboard", "choice", "", "models", "默认分镜写作模型", MODEL_CHOICES,
          "管线设置和个人分镜模型优先。留空沿用原来的默认 AI 模型。"),

    # -- 需求雷达插件（app/plugins/demand_radar.py）---------------------------------
    Field("demand_radar_model", "choice", "", "demand_radar", "需求雷达模型", MODEL_CHOICES,
          "留空跟随默认模型。可以选「外部 Agent」类型的供应商，交给管理员电脑上的 Codex / Claude Code 来写。"),
    Field("demand_radar_daily", "bool", True, "demand_radar", "每天自动生成", (),
          "距上一份满一天就自动再生成一份；关掉后只在页面上点「生成」时才做。"),

    # -- collection ---------------------------------------------------------
    Field("webpage_fetch_enabled", "bool", True, "collection", "自动补全网页正文", (),
          "打开文章时抓取原网页，正文单独缓存；保留订阅源原有内容。由 browser 服务处理。"),
    Field("webpage_prefetch_enabled", "bool", True, "collection", "提前抓取订阅源最新文章", (),
          "后台为每个启用的网站来源预取最新文章，减少打开时的等待。"),
    Field("webpage_prefetch_per_feed", "int", 2, "collection", "每个来源预取最新几篇", (), "范围 1–10，历史文章在打开时补抓。"),
    Field("webpage_browser_fallback", "bool", True, "collection", "网页抓取失败时尝试浏览器渲染", (),
          "用于需要 JavaScript 的页面。遇到登录或人机验证时显示原因，保留已有内容。"),
    # AI 助手（网页右侧那一栏，api/agent.py，2026-12-03）。模型要支持工具调用（function calling）。
    Field("agent_model", "choice", "", "agent", "AI 助手模型", MODEL_CHOICES,
          "网页右侧 AI 助手用的模型，需要支持工具调用（function calling）。留空跟随默认摘要模型。"),
    Field("agent_reasoning_effort", "choice", "", "agent", "AI 助手思考强度", ("", "low", "medium", "high"),
          "只有模型支持时才填；供应商不认这个参数会直接报错。"),
    Field("rss_interval_minutes", "int", env.rss_interval_minutes, "collection",
          "RSS 抓取间隔（分钟）"),
    # 订阅源目录里的 RSSHub 路由拼在这个地址后面（2026-12-03）。rsshub.app 拒绝非浏览器请求，默认用一个公共镜像；
    # 自建了就改成自己的。已经订阅的源存的是完整地址，改这里不影响它们。
    Field("rsshub_base_url", "str", "https://rsshub.rssforever.com", "collection", "RSSHub 实例地址", (),
          "「搜索订阅源」里的 RSSHub 路由会拼在这个地址后面。公共实例可能限流，建议自建后改成自己的地址。"),
    Field("website_interval_minutes", "int", 60, "collection", "网页订阅抓取间隔（分钟）"),
    Field("hackernews_interval_minutes", "int", env.hackernews_interval_minutes, "collection",
          "Hacker News 抓取间隔（分钟）"),
    Field("github_interval_minutes", "int", env.github_interval_minutes, "collection",
          "GitHub Trending 抓取间隔（分钟）"),
    Field("telegram_interval_minutes", "int", env.telegram_interval_minutes, "collection",
          "Telegram 抓取间隔（分钟）"),
    Field("twitter_interval_minutes", "int", 30, "collection",
          "X (Twitter) 抓取间隔（分钟）"),
    Field("reddit_interval_minutes", "int", 30, "collection",
          "Reddit 抓取间隔（分钟）", (),
          "实测这台机器出网的 IP 大约每分钟只能问 Reddit 一次，所以一轮里"
          "每个版块之间会强制等待，版块多的时候一轮会拉长。"),
    Field("douyin_hot_interval_minutes", "int", 60, "collection",
          "抖音热榜抓取间隔（分钟）", (),
          "匿名网页接口，直连不走代理。返回空内容会记为失败。"),
    Field("xhs_hot_60s_interval_minutes", "int", 120, "collection",
          "小红书热榜（第三方 60s 接口）抓取间隔（分钟）", (),
          "经第三方公开接口 60s.viki.moe 获取，随时可能失效；不想用就在侧栏停用这个源。"),
    Field("twitter_bridge", "str", "", "collection",
          "X (Twitter) 桥接地址（备用）", (),
          "X 账号的时间线默认直连 X 网页版接口，用「需求雷达 → X 账号 auth_token」那个号，不用填这里。"
          "只有没填 auth_token 时才用这个桥接地址：含 {handle} 占位符，例如自建 RSSHub 的 "
          "https://your-rsshub/twitter/user/{handle}。两样都没有，X 源不抓取。"),
    Field("retention_days", "int", env.retention_days, "collection",
          "内容保留天数", (), "填 0 表示永久保留。加星的内容永远不会被清理。"),

    # -- github issue -------------------------------------------------------
    # 网页里按快捷键弹出「新建 Issue」，由后端带着 token 调 GitHub API（token 加密入库，不回传浏览器）。
    Field("github_issue_token", "secret", "", "github", "GitHub Access Token", (),
          "填了才能发 Issue。推荐用 Fine-grained token：只选下面那个仓库，权限里 Issues 设为 Read and write；"
          "经典 token 则需要 repo（私有仓库）或 public_repo（公开仓库）。留空不改动已保存的 token。"),
    Field("github_issue_repo", "str", "", "github", "Issue 发到哪个仓库", (),
          "格式 owner/repo，例如 your-name/infohub。留空则不能发 Issue。"),
    Field("github_issue_labels", "str", "", "github", "默认标签", (),
          "逗号分隔，例如 bug,来自网页。标签在仓库里不存在时 GitHub 会自动创建。留空不加标签。"),

    # -- demand radar -------------------------------------------------------
    # 按关键词找「有人在求工具 / 愿意付钱」的帖子。搜索词本身是侧栏里的源（加删源就是改方向），
    # 这里只放账号和频率（小红书、抖音等的搜索号在「发布 → 自媒体账号」里，标识叫 radar）。
    # 这几类源默认开痛点扫描，打分见上面的「痛点雷达」。
    Field("x_search_auth_token", "secret", "", "radar", "X 账号 auth_token", (),
          "X 搜索和 X 账号时间线都用这个号（2026-10-10 起不再经 RSSHub）。要一个登录的 X 账号：浏览器登录 x.com 后，在开发者工具 → Application → Cookies 里"
          "复制 auth_token 的值。务必用小号——自动搜索有被限制的风险。留空则 X 搜索源不抓取。"),
    Field("x_search_interval_minutes", "int", 1440, "radar", "X 搜索间隔（分钟）", (),
          "默认一天一轮。每个搜索词一轮请求一次；调太密容易被 X 限流。"),
    Field("x_search_per_query", "int", 20, "radar", "X 每个搜索词取几条"),
    Field("social_search_interval_minutes", "int", 1440, "radar", "国内平台搜索间隔（分钟）", (),
          "抖音 / B 站 / 快手 / 小红书的「平台:搜索词」源多久搜一轮。默认一天一轮：用的是登录的号，搜多了会被风控。"),
    Field("social_search_per_query", "int", 20, "radar", "国内平台每个搜索词取几条"),
    Field("xhs_search_interval_minutes", "int", 1440, "radar", "小红书搜索间隔（分钟）", (),
          "默认一天一轮。用小红书的搜索号（标识 radar 的号，在「发布 → 自媒体账号」里扫码）去搜；"
          "那个号每搜一次、每开一条详情都会被平台记账，别调太密。"),
    Field("xhs_search_details", "int", 3, "radar", "小红书每个词开几条详情", (),
          "搜索结果只有标题；标题像在求助的才开详情取正文。填 0 只要标题。"),
    Field("v2ex_interval_minutes", "int", 180, "radar", "V2EX 抓取间隔（分钟）"),
    Field("epwk_interval_minutes", "int", 1440, "radar", "一品威客抓取间隔（分钟）", (),
          "任务大厅只能匿名看第一页，一天一轮足够。"),
    Field("epwk_details", "int", 8, "radar", "一品威客每个分类开几条详情", (),
          "按任务号取最新的几条开详情拿需求描述；其余只有标题和预算。"),

    # -- 审美专栏 -------------------------------------------------------------
    Field("design_hour", "int", 8, "design", "审美专栏每天几点抓取", (),
          "Behance / Dribbble / Awwwards 每天到这个钟点后抓一轮当天的新作品；错过了（容器重启）会在下一次检查时补抓。"),
    Field("design_timezone", "str", "Europe/London", "design", "审美专栏时区", (),
          "上面的钟点按这个时区算，例如 Europe/London、Asia/Shanghai。"),

    # -- 注册与会员（多用户，2026-12-05）------------------------------------------
    Field("signup_mode", "choice", "closed", "billing", "注册方式", ("open", "invite", "closed"),
          "open 任何人可注册；invite 需填邀请码或有效兑换码；closed 只能管理员在用户管理里建号。"),
    Field("signup_invite_code", "secret", "", "billing", "邀请码", (),
          "邀请制时注册要填的码。留空则邀请制下只有兑换码能注册。"),
    Field("billing_purchase_note", "str", "", "billing", "购买说明", (),
          "显示在会员页「怎么买兑换码」处：写上购买链接、微信号或店铺地址。"),
    Field("plan_free_max_feeds", "int", 100, "billing", "免费用户最多订阅几个源"),
    Field("plan_free_ai_daily", "int", 20, "billing", "免费用户每天手动 AI 次数", (),
          "阅读器里手动点「摘要 / 翻译 / AI 页面」各算一次；已经生成过的直接看不算。"),
    Field("plan_creator_max_feeds", "int", 1000, "billing", "创作者最多订阅几个源"),
    Field("plan_creator_ai_daily", "int", 300, "billing", "创作者每天手动 AI 次数"),
)

BY_KEY = {f.key: f for f in EDITABLE}

_cache: dict[str, Any] = {}
_cache_at = 0.0


def _coerce(field: Field, raw: str) -> Any:
    if field.kind == "int":
        try:
            return int(raw)
        except ValueError:
            return field.default
    if field.kind == "bool":
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    return raw


def load(db: Session, *, fresh: bool = False) -> dict[str, Any]:
    """Effective settings: env defaults with database overrides applied."""
    global _cache, _cache_at
    if not fresh and _cache and (time.monotonic() - _cache_at) < CACHE_TTL:
        return _cache

    values: dict[str, Any] = {f.key: f.default for f in EDITABLE}
    try:
        for row in db.execute(select(AppSetting)).scalars():
            field = BY_KEY.get(row.key)
            if field is not None:
                raw = reveal(row.value) if field.kind == 'secret' else row.value
                values[field.key] = _coerce(field, raw)
    except VaultError:
        raise
    except Exception:
        # A missing table on first boot must not take the API down.
        logger.warning("could not read app_settings; using environment defaults", exc_info=True)

    _cache, _cache_at = values, time.monotonic()
    return values


def save(db: Session, updates: dict[str, Any]) -> dict[str, Any]:
    global _cache_at
    for key, value in updates.items():
        field = BY_KEY.get(key)
        if field is None:
            continue
        # An empty secret means "leave it alone", so a UI that never echoes the
        # current key back cannot wipe it by round-tripping the form.
        if field.kind == "secret" and not str(value).strip():
            continue
        text = str(value).lower() if field.kind == "bool" else str(value)
        if field.kind == "secret":
            text = protect(text, force=True)
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=text))
        else:
            row.value = text
    db.flush()
    _cache_at = 0.0
    return load(db, fresh=True)


def _provider_choices(db: Session, current: Any, *, allow_empty: bool = False) -> list[str]:
    """「AI 供应商」里启用的每个模型一项（供应商名/模型名）；当前值不在里面也放进去，免得页面上显示成空。"""
    import json

    from ..models import AIProvider

    out: list[str] = []
    for p in db.execute(select(AIProvider).where(AIProvider.enabled.is_(True)).order_by(AIProvider.id)).scalars():
        try:
            models = json.loads(p.models or "[]")
        except ValueError:
            models = []
        out.extend(f"{p.name}/{m}" for m in models if isinstance(m, str) and m)
    cur = str(current or "").strip()
    if cur and cur not in out:
        out.insert(0, cur)
    out = out or list(MODEL_CHOICES)
    return [""] + out if allow_empty else out


def describe(db: Session) -> list[dict[str, Any]]:
    """Field metadata plus current values, for rendering the settings page."""
    current = load(db, fresh=True)
    out = []
    for f in EDITABLE:
        value = current[f.key]
        out.append(
            {
                "key": f.key,
                "kind": f.kind,
                "group": f.group,
                "label": f.label,
                "choices": _provider_choices(db, value, allow_empty=f.key in {"pain_model", "translate_model", "ai_page_model", "model_createhub_storyboard", "agent_model", "demand_radar_model"}) if f.key in PROVIDER_MODEL_KEYS else list(f.choices),
                "help": f.help,
                # Never send a stored secret back to the browser; just say whether one is set.
                "value": "" if f.kind == "secret" else value,
                "is_set": bool(value) if f.kind == "secret" else None,
            }
        )
    return out
