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


# 实测能用的模型（2026-09-10 / 09-14 经 pi 实跑，过程记在 tools/content-pipeline/models.yaml）。
# 只做下拉选项：真正生效的是宿主机上的 models.env，由工作台助手按下面这几个设置渲染。
# pi 的请求全走 7890 代理，到得了境外、到不了国内 —— deepseek 官方、硅基流动这类
# 国内直连网关在这台机器上用不了，所以不列进来。
MODEL_CHOICES: tuple[str, ...] = (
    "nai-chat/deepseek-v4.1-flash",
    "nai-chat/deepseek-v4-pro",
    "nai-chat/hy4-preview",
    "nai-chat/kimi-k3",
    "nai-chat/glm-5.3",
    "nai-chat/gpt-5.6-sol",
)

# 讲解图（tuoken explain-gen.mjs）的生图模型：junli 网关上标成 image 的那些
# （2026-10-03 经 beatreel 的 /models 列出来的）。只走 junli，前缀 junli/ 是写给人看的，
# 也让工作台助手（ops_runner.py）的「像不像 provider/model」检查认它。
EXPLAIN_IMAGE_CHOICES: tuple[str, ...] = (
    "junli/gpt-image-2.5-sunburst",
    "junli/gpt-image-2.5",
    "junli/gpt-image-2.5-flare",
    "junli/gpt-image-2",
    "junli/nano-banana-pro",
    "junli/nano-banana-2",
    "junli/grok-image",
    "junli/flux-klein-2",
)

EDITABLE: tuple[Field, ...] = (
    # -- translation --------------------------------------------------------
    Field("translate_provider", "choice", env.translate_provider, "translation",
          "翻译服务", ("google", "libre", "none"),
          "google 免费且无需密钥；libre 连接你自建的 LibreTranslate；none 关闭翻译。"),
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
    # One endpoint and one key, shared by every model-using feature. Each
    # feature may override the model, which is how a cheap model can do the
    # per-post scoring while a stronger one writes the digest.
    Field("ai_enabled", "bool", env.ai_enabled, "ai", "启用 AI 摘要"),
    Field("ai_base_url", "str", env.ai_base_url, "ai", "API 地址", (),
          "任何兼容 OpenAI 协议的接口都可以。当前用的是 https://nai.artai.cfd/v1。"
          "注意结尾的 /v1 不能省——省掉后网关会返回 200 加一个 HTML 首页，"
          "只看状态码的检查会误判成通了。"),
    Field("ai_api_key", "secret", env.ai_api_key, "ai", "API 密钥"),
    Field("ai_model", "str", env.ai_model, "ai", "默认模型"),

    # -- pain radar ---------------------------------------------------------
    Field("pain_enabled", "bool", False, "pain", "启用痛点打分", (),
          "只对勾了「痛点扫描」的源生效，不会去扫整条时间线。"),
    Field("pain_model", "str", "", "pain", "打分模型", (),
          "留空则用上面的默认模型。这一步调用量最大，适合挂便宜的模型。"),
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
    Field("report_provider", "str", "nai-chat", "report", "pi 的 provider", (),
          "宿主机 runner 调 `pi --provider` 用的名字，要在 pi 的 models.json 里存在，"
          "而且那条 provider 的 `api` 必须是 openai-completions。"
          "同一个网关的 openai-responses 通道拿不到 glm/deepseek 这些模型（实测 404）。"),
    Field("report_model", "str", "glm-5.3-flash", "report", "日报模型", (),
          "runner 调 `pi --model` 用。"),
    Field("report_retention_days", "int", 120, "report", "日报保留天数", (), "填 0 表示永久保留。"),
    # M4 AI 代理层（2026-10-09，docs/modules.md）：日报改由 worker 容器里的 PydanticAI 代理写，
    # 模型和 key 来自「AI 供应商」。pi 那条路（宿主机 report_runner + infohub-report.timer）只留作回退，
    # 两条路不会抢同一天：选 agent 时 /reports/jobs/next 不再给 runner 发活。
    Field("report_generator", "choice", "agent", "report", "日报由谁写", ("agent", "pi"),
          "agent：InfoHub 自己写（用「日报写稿模型」，模型和 key 在「AI 供应商」里）。"
          "pi：旧路，宿主机上的 pi 写。新路出问题时切回 pi 就行，不用改代码。"),

    # -- createhub ----------------------------------------------------------
    # 视频线的开关。每一个都是系统总览页上的一条「连线」：关掉就是把两个模块断开，
    # 不用改代码，也不用去动 systemd 单元。
    Field("createhub_line_material", "bool", True, "createhub", "素材视频这条线（总开关）", (),
          "产线流程图上「素材视频」那一行的开关：关掉后，收藏不再自动排、日报里也不再自动挑选题。"
          "你在阅读器里点「🎬 做成视频」、在视频页里手动搜一篇，不受它管。"),
    Field("createhub_daily_auto", "bool", True, "createhub", "日报生成后自动出日报片", (),
          "日报一生成完就排一条日报视频。关掉后日报照常生成，视频要在 CreateHub 里手动排。"),
    Field("createhub_material_on_star", "bool", True, "createhub", "收藏的文章自动出片", (),
          "在阅读器里点 ★ 收藏的文章自动进素材队列。"),
    Field("createhub_autoselect_enabled", "bool", True, "createhub", "从日报里自动挑选题出片", (),
          "不用收藏：日报生成后，按日报里的排序自动挑几条单独做成视频。"
          "写稿时 pi 还会按写作规范再判一次，撑不起一条片子的会自动退回。"),
    Field("createhub_autoselect_per_day", "int", 2, "createhub", "每份日报自动挑几条", (),
          "一条片子在服务器上要跑四五十分钟，而且同一时间只出一条，挑多了会排到第二天。"),
    Field("createhub_autoselect_exclude", "str", "", "createhub", "自动挑选时排除的关键词", (),
          "逗号分隔。标题、来源或日报点评里出现任何一个就跳过，例如：招聘,融资,抽奖。"),
    Field("createhub_tutorial_enabled", "bool", False, "createhub", "每天自动出 WorkBuddy 教程片", (),
          "从 WorkBuddy 实战蓝皮书和社区案例里带截图的小节，按顺序每天排几条做成教程视频"
          "（一个小节一条，不经 pi 写稿，排过的不再排）。到上面日报的钟点之后排。"),
    Field("createhub_tutorial_per_day", "int", 3, "createhub", "每天出几条教程片", (),
          "和新闻片排同一个队，按先来后到出，同一时间只出一条。"),
    Field("createhub_tutorial_auto_upload", "bool", False, "createhub", "教程片也自动上传", (),
          "教程片用的是别人写的教程和截图（简介里会带上出处），默认出完停在「待确认」等你看。"
          "要「出片后自动上传」也开着，这个开关才起作用。"),
    Field("createhub_screenshots", "bool", True, "createhub", "新闻片自动截原网页", (),
          "写稿时把原文、官方公告、讨论串截下来，关键那句标黄；片子讲到那条事实就切到截图。"),
    Field("createhub_auto_upload", "bool", False, "createhub", "出片后自动上传（跳过人工确认）", (),
          "打开后新出的片子不再停在「待确认」，直接交给上传线发出去。"
          "发出去就收不回，建议先看几条片子的质量再打开。只影响打开之后才开始出的片子。"),
    # 出片引擎（2026-10-03 加）。legacy = 原来那条：pi 写稿 + 外行复述 + tuoken 出片；
    # beatreel = 独立的开源引擎（TangQi001/beatreel），自己写分镜、配音、渲染，教程截图原样配进画面。
    # 两条出来的片子都落进内容工厂 3-待确认，后面的确认、发布不分引擎。
    Field("createhub_engine", "choice", "legacy", "createhub", "出片引擎", ("legacy", "beatreel"),
          "legacy：pi 写稿、外行复述两轮、tuoken 出片（截原网页、讲解图），慢但稳。"
          "beatreel：素材正文和教程截图交给 beatreel 写分镜出片，快、模板多，没有外行复述。"
          "工作台上传的素材包不看这个开关，一律走 beatreel。只影响改完之后才认领的任务。"),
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
    Field("createhub_upload_douyin", "bool", True, "createhub", "上传到抖音"),
    Field("createhub_upload_bilibili", "bool", True, "createhub", "上传到 B 站"),
    Field("createhub_upload_kuaishou", "bool", True, "createhub", "上传到快手"),
    Field("createhub_upload_xiaohongshu", "bool", False, "createhub", "上传到小红书", (),
          "小红书每次发布都要扫码验证，自动上传基本发不出去，默认关。"),
    # 2026-10-05：五条写死的自动线迁移成节点式视频管线（services/flows_migrate.py）。
    # worker 第一次起来时迁一次、把它置 true；之后不再迁。手动改回 false 会再迁一次——
    # 已经有同名默认管线的会跳过，不会重复建。
    Field("createhub_flows_migrated", "bool", False, "createhub", "自动出片已迁移成视频管线", (),
          "内部标记：五条自动线（日报片、日报挑选题、收藏出片、教程片、文件夹管线）已经迁成视频管线，"
          "旧开关已关掉。一般不用动。"),

    # -- models -------------------------------------------------------------
    # 产线上调模型的几处。值写成 provider/model。
    #
    # 键名和 models.yaml 里的渠道名是**一一对应的**：`model_` + 渠道名（横杠换下划线）。
    # 宿主机上的工作台助手（ops_runner.py）每分钟按这个约定把值写回 models.yaml，再渲染成
    # systemd 读的 models.env（tools/content-pipeline/apply.mjs）。所以改模型在网页上改就行，
    # 不用 ssh 上去改文件；下一次跑的那个单元就用新值。
    Field("model_infohub_report", "choice", "nai-chat/deepseek-v4.1-flash", "models",
          "日报写稿模型", MODEL_CHOICES,
          "每天把前一天的信息源汇总成日报。改完下一份日报生效。"
          "「日报」页里的 pi provider 和日报模型是旧设置，以这里为准。"
          "写成「供应商名/模型名」，供应商名要在「AI 供应商」里有。"),
    Field("model_content_factory_daily", "choice", "nai-chat/deepseek-v4.1-flash", "models",
          "视频写稿 · 外行复述 · 每日图文模型", MODEL_CHOICES,
          "CreateHub 新闻片的写稿、写完之后的外行复述，以及内容工厂每天 07:00 的图文稿，"
          "用的都是它。只影响改完之后才认领的任务。"),
    Field("model_tuoken_pi", "choice", "nai-chat/deepseek-v4.1-flash", "models",
          "教程写稿 · 成稿分镜模型", MODEL_CHOICES,
          "tuoken 调 pi 的两处：每天 06:00 写教程草稿，和出片前把稿子拆成分镜 plan.mjs。"
          "这两处读的是同一对环境变量，只能一起换。"),
    Field("model_explain_image", "choice", "junli/gpt-image-2.5-sunburst", "models",
          "讲解图生图模型", EXPLAIN_IMAGE_CHOICES,
          "老引擎（tuoken）出片前画讲解图用的模型，走 junli 网关。一条片子约 8 张、6–10 分钟。"
          "beatreel 引擎的生图模型在「beatreel 引擎」那一页单独设。"),

    # -- collection ---------------------------------------------------------
    Field("rss_interval_minutes", "int", env.rss_interval_minutes, "collection",
          "RSS 抓取间隔（分钟）"),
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
    Field("mediacrawler_interval_minutes", "int", 20, "collection",
          "国内平台抓取间隔（分钟）", (),
          "一个源要两轮才出内容：这一轮发起任务，下一轮收结果。"
          "边车同时只能跑一个任务，多个源会排队。"),
    Field("mediacrawler_url", "str", "", "collection",
          "MediaCrawler 服务地址", (),
          "国内平台（小红书/抖音/B站/知乎等）的采集边车，例如 http://mediacrawler:8000。"
          "留空则这些源不抓取。"),
    Field("douyin_hot_interval_minutes", "int", 60, "collection",
          "抖音热榜抓取间隔（分钟）", (),
          "匿名网页接口，直连不走代理。返回空内容会记为失败。"),
    Field("xhs_hot_60s_interval_minutes", "int", 120, "collection",
          "小红书热榜（第三方 60s 接口）抓取间隔（分钟）", (),
          "经第三方公开接口 60s.viki.moe 获取，随时可能失效；不想用就在侧栏停用这个源。"),
    Field("twitter_bridge", "str", "", "collection",
          "X (Twitter) 桥接地址", (),
          "X 没有免费 RSS，需自备桥接。填含 {handle} 占位符的地址，"
          "例如自建 RSSHub 的 https://your-rsshub/twitter/user/{handle}。留空则 X 源不抓取。"),
    Field("retention_days", "int", env.retention_days, "collection",
          "内容保留天数", (), "填 0 表示永久保留。加星的内容永远不会被清理。"),

    # -- demand radar -------------------------------------------------------
    # 按关键词找「有人在求工具 / 愿意付钱」的帖子。搜索词本身是侧栏里的源（加删源就是改方向），
    # 这里只放账号、边车地址和频率。这几类源默认开痛点扫描，打分见上面的「痛点雷达」。
    Field("x_search_auth_token", "secret", "", "radar", "X 账号 auth_token", (),
          "X 搜索要一个登录的 X 账号：浏览器登录 x.com 后，在开发者工具 → Application → Cookies 里"
          "复制 auth_token 的值。务必用小号——自动搜索有被限制的风险。留空则 X 搜索源不抓取。"),
    Field("x_search_interval_minutes", "int", 1440, "radar", "X 搜索间隔（分钟）", (),
          "默认一天一轮。每个搜索词一轮请求一次；调太密容易被 X 限流。"),
    Field("x_search_per_query", "int", 20, "radar", "X 每个搜索词取几条"),
    Field("xhs_mcp_url", "str", "", "radar", "xiaohongshu-mcp 地址", (),
          "小红书搜索靠这个边车（ops/xhs-mcp/README.md），例如 http://host.docker.internal:18060。"
          "留空则小红书搜索源不抓取。"),
    Field("xhs_mcp_token", "secret", "", "radar", "xiaohongshu-mcp 口令", (),
          "边车启动时 -token 设的值；边车只监听本机、没设口令就留空。"),
    Field("xhs_search_interval_minutes", "int", 1440, "radar", "小红书搜索间隔（分钟）", (),
          "默认一天一轮。登录的那个号每搜一次、每开一条详情都会被平台记账，别调太密。"),
    Field("xhs_search_details", "int", 3, "radar", "小红书每个词开几条详情", (),
          "搜索结果只有标题；标题像在求助的才开详情取正文。填 0 只要标题。"),
    Field("v2ex_interval_minutes", "int", 180, "radar", "V2EX 抓取间隔（分钟）"),
    Field("epwk_interval_minutes", "int", 1440, "radar", "一品威客抓取间隔（分钟）", (),
          "任务大厅只能匿名看第一页，一天一轮足够。"),
    Field("epwk_details", "int", 8, "radar", "一品威客每个分类开几条详情", (),
          "按任务号取最新的几条开详情拿需求描述；其余只有标题和预算。"),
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
                values[field.key] = _coerce(field, row.value)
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
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=text))
        else:
            row.value = text
    db.flush()
    _cache_at = 0.0
    return load(db, fresh=True)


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
                "choices": list(f.choices),
                "help": f.help,
                # Never send a stored secret back to the browser; just say whether one is set.
                "value": "" if f.kind == "secret" else value,
                "is_set": bool(value) if f.kind == "secret" else None,
            }
        )
    return out
