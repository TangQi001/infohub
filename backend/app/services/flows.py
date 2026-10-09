"""节点式视频管线（2026-10-05）：图的格式、校验、一次运行、触发。约定写在 docs/flows.md。

一条管线 = 一张图（video_pipelines.graph）：触发 → 素材 → 筛选 → 出片 → 确认 → 发布。
**执行不另起一套**：跑一次就是按节点挑出素材，用 services/createhub.py 现成的 enqueue_* 排进
CreateHub 视频队列（create_tasks），每条任务带上这条管线此刻的设置快照（task.options）。
队列以下（出片调度 → 出片引擎 → 稿件台 → watch.mjs → 分发器）不变。

触发：
* 定时（trigger.schedule）：worker 每分钟 schedule_pass 看一次，过了点、今天这个节点还没跑过就记一条运行；
* 事件（trigger.report / trigger.star）：接口里 record_event 只记一条 pending，worker 一分钟内执行；
* 手动（POST /api/pipelines/{id}/run）：从每个触发节点出发，没有事件上下文。

去重：每条素材有自己的 slug（同一篇文章、同一个教程小节、同一个文件只有一条任务），
已经有任务的——不管排着、做完还是**失败**——都跳过、不算数。失败的不自动复活：
enqueue_* 会把 failed 改回 pending 再烧一次付费会话，那是人看过日志之后的事（MAX_ATTEMPTS 的来历）。
所以这里先按 enqueue_* 自己认的那个键查一遍，查到就不调它。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import deque
from collections.abc import Callable
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    CreateTask,
    CreateTaskKind,
    DailyReport,
    Entry,
    Feed,
    OpsRequest,
    PipelineRun,
    ReportStatus,
    VideoPipeline,
)
from . import createhub, llm, pipelines, reports, runtime_settings
from .accounts import ARTICLE_PLATFORMS, KEY_RE, PLATFORMS
from . import article_flow
from .file_roots import FILE_ROOTS

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 节点类型（GET /api/pipelines/node-types 原样返回）

STREAMS = ("run", "items", "videos")
DAYS = ("每天", "工作日", "周末")
NODE_ID_RE = re.compile(r"[a-z0-9]{1,12}")
TIME_RE = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
MAX_NODES = 60
MAX_COUNT = 50


def _f(key: str, kind: str, label: str, default: Any, help: str = "", choices: list | None = None,
       when: dict | None = None) -> dict:
    """when = {"field": 另一个字段的 key, "in": [值…]}：那个字段的值不在列表里时，表单上不显示这一项。
    只管显示——藏起来的字段照样校验、照样存（换回那个引擎时原来的值还在）。"""
    out = {"key": key, "kind": kind, "label": label, "help": help, "default": default}
    if choices is not None:
        out["choices"] = choices
    if when is not None:
        out["when"] = when
    return out


# 视频生成节点的「这条管线用哪个模型」（2026-10-08）。下拉选项直接借设置页那几项的，不另抄一份：
# 设置里加了新模型，这里跟着有。"" = 跟设置走（认领那一刻 models.env 里是什么就用什么）。
def _model_choices(setting: str) -> list[str]:
    return [""] + list(runtime_settings.BY_KEY[setting].choices)


# 老引擎的三项只在引擎是 legacy / follow 时显示，beatreel 的三项只在 beatreel / follow 时显示：
# follow 认领时才知道走哪个引擎，两边都可能用上。
WHEN_LEGACY = {"field": "engine", "in": ["follow", "legacy"]}
WHEN_BEATREEL = {"field": "engine", "in": ["follow", "beatreel"]}
# 快照 models 里的键 ← 节点字段（docs/flows.md「一次运行」3）。
MODEL_FIELDS = {
    "write": "write_model", "render": "render_model", "image": "image_model",
    "beatreel_llm": "beatreel_llm", "beatreel_image": "beatreel_image", "beatreel_voice": "beatreel_voice",
}
MODEL_NAME_MAX = 200


NODE_TYPES: list[dict] = [
    # -- 触发 ---------------------------------------------------------------
    {
        "type": "trigger.schedule", "category": "trigger", "label": "定时", "icon": "⏰",
        "desc": "每天到点跑一次（北京时间）。", "accepts": [], "emits": "run",
        "fields": [
            _f("time", "time", "时间", "08:00", "HH:MM，北京时间（日报时区）。过了这个点、今天还没跑过就跑。"),
            _f("days", "choice", "哪几天", "每天", "", list(DAYS)),
        ],
    },
    {
        "type": "trigger.report", "category": "trigger", "label": "日报生成完", "icon": "📰",
        "desc": "日报生成完时跑（带着那份日报）。", "accepts": [], "emits": "run", "fields": [],
    },
    {
        "type": "trigger.star", "category": "trigger", "label": "收藏一篇", "icon": "⭐",
        "desc": "阅读器里收藏一篇时跑（带着那篇）。", "accepts": [], "emits": "run", "fields": [],
    },
    {
        "type": "trigger.manual", "category": "trigger", "label": "手动", "icon": "👆",
        "desc": "只在点「现在跑一次」时跑。", "accepts": [], "emits": "run", "fields": [],
    },
    # -- 素材 ---------------------------------------------------------------
    {
        "type": "source.report_daily", "category": "source", "label": "日报本身", "icon": "🗞️",
        "desc": "日报本身做一条「今天发生了什么」（触发带来的日报，没有就用最新一份）。",
        "accepts": ["run"], "emits": "items", "fields": [],
    },
    {
        "type": "source.report_items", "category": "source", "label": "日报里的文章", "icon": "📋",
        "desc": "日报里列出的文章，按日报里的顺序（没有原文链接、已被清理的条目不算）。",
        "accepts": ["run"], "emits": "items", "fields": [],
    },
    {
        "type": "source.starred", "category": "source", "label": "收藏的文章", "icon": "🌟",
        "desc": "触发带来的那篇收藏；没有就取最近几天的收藏里还没做过的。",
        "accepts": ["run"], "emits": "items",
        "fields": [_f("lookback_days", "int", "往回看几天", 3, "没有触发带来的那篇时，取发布时间在这几天内、收藏着的文章。")],
    },
    {
        "type": "source.tutorial_library", "category": "source", "label": "教程库", "icon": "📚",
        "desc": "教程库（WorkBuddy 蓝皮书、社区案例、网络教程）里还没做过的小节，按顺序。",
        "accepts": ["run"], "emits": "items", "fields": [],
    },
    {
        "type": "source.tutorial_topics", "category": "source", "label": "教程选题池", "icon": "✏️",
        "desc": "WorkBuddy 教程写作：先出已经写好、还没做成视频的教程稿，再出选题池里没写的题"
                "（出片时才写，模型用「模型设置」里的 tuoken-pi）。池子不够 9 个题时自动补一批。",
        "accepts": ["run"], "emits": "items",
        "fields": [
            _f("use_drafts", "bool", "先用已经写好的稿", True,
               "tuoken 写稿定时器以前写好、停在看板「待编辑」的那些。关掉就只从选题池取新题。"),
        ],
    },
    {
        "type": "source.folder", "category": "source", "label": "文件夹", "icon": "📁",
        "desc": "「文件」里一个文件夹的子项（子文件夹或 md/txt），按名字顺序，做过的跳过。",
        "accepts": ["run"], "emits": "items",
        "fields": [_f("folder", "folder", "文件夹", {"root": "", "path": ""}, "子文件夹一条、每篇 md/txt 一条。")],
    },
    # -- 筛选 ---------------------------------------------------------------
    {
        "type": "filter.keywords", "category": "filter", "label": "关键词", "icon": "🔍",
        "desc": "标题/来源/摘要里含或不含这些词。", "accepts": ["items"], "emits": "items",
        "fields": [
            _f("include", "str", "必须含（任一）", "", "逗号分隔；留空不限。"),
            _f("exclude", "str", "不能含", "", "逗号分隔，例如：招聘,融资,抽奖。"),
        ],
    },
    {
        "type": "filter.limit", "category": "filter", "label": "取前几条", "icon": "✂️",
        "desc": "只留前 N 条（每次运行）。", "accepts": ["items"], "emits": "items",
        "fields": [_f("count", "int", "几条", 2)],
    },
    {
        "type": "filter.daily_quota", "category": "filter", "label": "每天限额", "icon": "📅",
        "desc": "这条管线今天最多排 N 条（已排的算进去）。", "accepts": ["items"], "emits": "items",
        "fields": [_f("per_day", "int", "每天几条", 1)],
    },
    {
        "type": "filter.ai_pick", "category": "filter", "label": "AI 挑选", "icon": "🤖",
        "desc": "让 AI 按要求从候选里挑 N 条。", "accepts": ["items"], "emits": "items",
        "fields": [
            _f("instruction", "text", "挑选要求", "", "例如：挑普通人也看得懂、和 AI 工具有关的。"),
            _f("count", "int", "挑几条", 1),
        ],
    },
    # -- 出片 ---------------------------------------------------------------
    {
        "type": "generate.video", "category": "generate", "label": "视频生成", "icon": "🎬",
        "desc": "排进视频队列出片。", "accepts": ["items"], "emits": "videos",
        "fields": [
            _f("engine", "choice", "出片引擎", "follow", "follow：跟设置里的出片引擎走（认领那一刻的值）。",
               ["follow", "legacy", "beatreel"]),
            _f("template", "template", "beatreel 模板", "", "留空跟设置走；auto 让 AI 挑。"),
            _f("aspect", "choice", "画面方向", "", "留空跟设置走。", ["", "9:16", "16:9"]),
            _f("brief", "text", "要求", "", "交给每条视频的写稿要求：受众、口吻、时长、重点。"),
            _f("screenshots", "bool", "截原网页", True, "新闻片写稿时截原文网页（老引擎）。"),
            # 这条管线自己的模型（2026-10-08）。留空 = 跟「模型设置」/「出片引擎」页走。只写名字，不写密钥。
            _f("write_model", "choice", "写稿模型（老引擎）", "",
               "pi 写口播稿和外行复述用的。留空跟设置「视频写稿 · 外行复述」走。",
               _model_choices("model_content_factory_daily"), WHEN_LEGACY),
            _f("render_model", "choice", "成稿模型（老引擎）", "",
               "tuoken 把稿子拆成分镜（plan.mjs）用的；教程选题池里还没写的题，初稿也用它写。留空跟设置「教程写稿 · 成稿分镜」走。",
               _model_choices("model_tuoken_pi"), WHEN_LEGACY),
            _f("image_model", "choice", "讲解图模型（老引擎）", "",
               "tuoken 画讲解图用的，走 junli。留空跟设置「讲解图生图模型」走。",
               _model_choices("model_explain_image"), WHEN_LEGACY),
            _f("beatreel_llm", "str", "写分镜模型（beatreel）", "",
               "beatreel 写分镜、挑模板用的模型名（它自己 llm 网关上的名字）。留空跟「出片引擎」页的设置走。",
               when=WHEN_BEATREEL),
            _f("beatreel_image", "str", "生图模型（beatreel）", "",
               "beatreel 生图的模型名。留空跟「出片引擎」页的设置走。", when=WHEN_BEATREEL),
            _f("beatreel_voice", "str", "配音音色（beatreel）", "",
               "beatreel 配音的音色 id（要是它当前配音服务认的音色）。留空跟「出片引擎」页的设置走。",
               when=WHEN_BEATREEL),
        ],
    },
    # -- 确认 ---------------------------------------------------------------
    {
        "type": "review.gate", "category": "review", "label": "确认", "icon": "👀",
        "desc": "auto：出完直接发；manual：停在稿件台「待确认」。", "accepts": ["videos"], "emits": "videos",
        "fields": [_f("mode", "choice", "方式", "auto", "", ["auto", "manual"])],
    },
    # -- 发布 ---------------------------------------------------------------
    {
        "type": "publish.accounts", "category": "publish", "label": "发布", "icon": "🚀",
        "desc": "发到哪些平台、哪个号。", "accepts": ["videos"], "emits": None,
        "fields": [_f("targets", "platform_accounts", "平台和账号", {},
                      "不在里面的平台不发；值是账号 key、default（默认号）或 ai（AI 按定位挑）。")],
    },
    {
        "type": "publish.article", "category": "publish", "label": "图文发布", "icon": "📝",
        "desc": "把素材写成文章（或原样），发到知乎、CSDN 这类图文平台。", "accepts": ["items"], "emits": None,
        "fields": [
            _f("targets", "article_accounts", "平台和账号", {},
               "不在里面的平台不发；值是账号 key、default（默认号）或 ai（AI 按定位挑）。账号要先在「自媒体账号」里加好并扫码登录。"),
            _f("write", "choice", "文章怎么来", "ai",
               "ai：让 AI 按素材写一篇原创文章（结尾带来源、标注 AI 辅助创作）；as_is：素材本身就是成文的 Markdown（文件夹里的稿子、日报）原样发。",
               ["ai", "as_is"]),
            _f("instruction", "text", "写作要求", "", "例如：面向刚入门的读者，口吻平实，多举例。",
               when={"field": "write", "in": ["ai"]}),
            _f("mode", "choice", "发布方式", "follow",
               "follow：跟设置里的「图文发布方式」走；draft：只存成平台草稿；publish：直接发布。",
               ["follow", "draft", "publish"]),
            _f("tags", "str", "标签", "", "逗号分隔，最多 5 个；AI 写的文章留空就用 AI 给的标签。知乎发布需要话题、CSDN 发布需要标签。"),
        ],
    },
]
TYPES: dict[str, dict] = {t["type"]: t for t in NODE_TYPES}


def _defaults(ntype: str) -> dict:
    return {f["key"]: json.loads(json.dumps(f["default"])) for f in TYPES[ntype]["fields"]}


# ---------------------------------------------------------------------------
# 图：读、规范化、校验


def load_graph(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        g = json.loads(raw)
    except ValueError:
        return None
    return g if isinstance(g, dict) else None


def normalize(graph: dict) -> dict:
    """补齐默认值、丢掉不认识的配置键。只对已经通过 validate 的图调用。"""
    nodes = []
    for n in graph.get("nodes") or []:
        cfg = _defaults(n["type"])
        for k, v in (n.get("config") or {}).items():
            if k in cfg:
                cfg[k] = v
        if n["type"] == "source.folder":
            fo = cfg.get("folder") or {}
            cfg["folder"] = {"root": str(fo.get("root") or ""), "path": _norm_path(str(fo.get("path") or ""))}
        nodes.append({"id": n["id"], "type": n["type"], "label": str(n.get("label") or "")[:60], "config": cfg})
    edges = [{"from": e["from"], "to": e["to"]} for e in graph.get("edges") or []]
    return {"nodes": nodes, "edges": edges}


def _norm_path(path: str) -> str:
    return (path or "").replace("\\", "/").strip().strip("/")


def _check_config(nid: str, ntype: str, cfg: Any, errors: list[dict]) -> None:
    def err(msg: str) -> None:
        errors.append({"node": nid, "message": msg})

    if cfg is None:
        return
    if not isinstance(cfg, dict):
        err("config 必须是对象")
        return
    for field in TYPES[ntype]["fields"]:
        key, kind = field["key"], field["kind"]
        if key not in cfg:
            continue
        v = cfg[key]
        label = field["label"]
        if kind == "int":
            if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v > MAX_COUNT:
                err(f"「{label}」要是 0–{MAX_COUNT} 的整数")
        elif kind == "bool":
            if not isinstance(v, bool):
                err(f"「{label}」要是 true/false")
        elif kind in ("str", "text", "template"):
            if not isinstance(v, str) or len(v) > 4000:
                err(f"「{label}」要是不超过 4000 字的文字")
            elif key in MODEL_FIELDS.values() and (len(v.strip()) > MODEL_NAME_MAX or any(ord(ch) < 32 or ord(ch) == 127 for ch in v)):
                # beatreel 那边按同样的规矩拒（200 字以内、单行），这里先拦住，免得存进去了出片时才失败。
                err(f"「{label}」要是 {MODEL_NAME_MAX} 字以内、一行的模型名")
        elif kind == "choice":
            if v not in field["choices"]:
                err(f"「{label}」只能是 {' / '.join(repr(c) for c in field['choices'])}")
        elif kind == "time":
            if not isinstance(v, str) or not TIME_RE.fullmatch(v):
                err(f"「{label}」要写成 HH:MM，例如 08:00")
        elif kind == "folder":
            if not isinstance(v, dict) or not isinstance(v.get("root", ""), str) or not isinstance(v.get("path", ""), str):
                err(f"「{label}」要是 {{root, path}}")
                continue
            root = v.get("root") or ""
            if root and root not in FILE_ROOTS:
                err(f"没有这个根目录：{root}")
            if any(part.startswith(".") for part in _norm_path(v.get("path") or "").split("/") if part):
                err("文件夹路径不合法")
        elif kind == "platform_accounts":
            if not isinstance(v, dict):
                err(f"「{label}」要是 {{平台: 账号}}")
                continue
            for plat, acc in v.items():
                if plat not in PLATFORMS:
                    err(f"不认识的平台：{plat}")
                elif not isinstance(acc, str) or not (acc in ("default", "ai") or KEY_RE.fullmatch(acc)):
                    err(f"{PLATFORMS[plat]}的账号要是账号 key、default 或 ai")
        elif kind == "article_accounts":
            if not isinstance(v, dict):
                err(f"「{label}」要是 {{平台: 账号}}")
                continue
            for plat, acc in v.items():
                if plat not in ARTICLE_PLATFORMS:
                    err(f"图文只能发到{'、'.join(ARTICLE_PLATFORMS.values())}，不认识：{plat}")
                elif not isinstance(acc, str) or not (acc in ("default", "ai") or KEY_RE.fullmatch(acc)):
                    err(f"{ARTICLE_PLATFORMS[plat]}的账号要是账号 key、default 或 ai")
    # source.folder 没选文件夹不拦着存：起手图、AI 起草的图都可能先空着，跑的时候这个节点报「还没选文件夹」、什么也不排。


def validate(graph: Any) -> list[dict]:
    """[{node, message}]，空列表就是没问题。node 是节点 id，整张图的问题 node 为 null。"""
    errors: list[dict] = []
    if not isinstance(graph, dict):
        return [{"node": None, "message": "图要是 {nodes, edges} 对象"}]
    nodes = graph.get("nodes")
    edges = graph.get("edges", [])
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return [{"node": None, "message": "nodes 和 edges 都要是列表"}]
    if len(nodes) > MAX_NODES:
        return [{"node": None, "message": f"节点太多（最多 {MAX_NODES} 个）"}]

    by_id: dict[str, dict] = {}
    for n in nodes:
        if not isinstance(n, dict):
            errors.append({"node": None, "message": "节点要是对象"})
            continue
        nid = n.get("id")
        if not isinstance(nid, str) or not NODE_ID_RE.fullmatch(nid):
            errors.append({"node": nid if isinstance(nid, str) else None,
                           "message": "节点 id 只能是 1–12 位小写字母或数字"})
            continue
        if nid in by_id:
            errors.append({"node": nid, "message": "节点 id 重复了"})
            continue
        ntype = n.get("type")
        if ntype not in TYPES:
            errors.append({"node": nid, "message": f"不认识的节点类型：{ntype}"})
            continue
        if n.get("label") is not None and (not isinstance(n["label"], str) or len(n["label"]) > 60):
            errors.append({"node": nid, "message": "名字要是 60 字以内的文字"})
        by_id[nid] = n
        _check_config(nid, ntype, n.get("config"), errors)

    if not any(TYPES[n["type"]]["category"] == "trigger" for n in by_id.values()):
        errors.append({"node": None, "message": "至少要有一个触发节点"})

    down: dict[str, list[str]] = {nid: [] for nid in by_id}
    seen_edges: set[tuple[str, str]] = set()
    for e in edges:
        if not isinstance(e, dict) or not isinstance(e.get("from"), str) or not isinstance(e.get("to"), str):
            errors.append({"node": None, "message": "连线要是 {from, to}"})
            continue
        a, b = e["from"], e["to"]
        if a not in by_id or b not in by_id:
            missing = a if a not in by_id else b
            errors.append({"node": missing if isinstance(missing, str) else None,
                           "message": f"连线 {a} → {b} 的一头不存在"})
            continue
        if a == b:
            errors.append({"node": a, "message": "节点不能连自己"})
            continue
        if (a, b) in seen_edges:
            errors.append({"node": b, "message": f"连线 {a} → {b} 重复了"})
            continue
        seen_edges.add((a, b))
        ta, tb = TYPES[by_id[a]["type"]], TYPES[by_id[b]["type"]]
        if ta["emits"] is None or ta["emits"] not in tb["accepts"]:
            errors.append({"node": b, "message": f"「{ta['label']}」不能接到「{tb['label']}」后面"})
            continue
        down[a].append(b)

    # 环：Kahn 排序排不完就是有环。
    indeg = {nid: 0 for nid in by_id}
    for a, outs in down.items():
        for b in outs:
            indeg[b] += 1
    q = deque(nid for nid, d in indeg.items() if d == 0)
    done = 0
    while q:
        nid = q.popleft()
        done += 1
        for b in down[nid]:
            indeg[b] -= 1
            if indeg[b] == 0:
                q.append(b)
    if done < len(by_id):
        stuck = [nid for nid, d in indeg.items() if d > 0]
        errors.append({"node": stuck[0] if stuck else None, "message": "连线绕成了环"})
        return errors

    from_triggers = _reachable(down, [nid for nid, n in by_id.items() if TYPES[n["type"]]["category"] == "trigger"])
    for nid, n in by_id.items():
        if n["type"] == "generate.video" and nid not in from_triggers:
            errors.append({"node": nid, "message": "视频生成节点没有接到任何触发上，永远不会跑"})
        if n["type"] == "publish.article" and nid not in from_triggers:
            errors.append({"node": nid, "message": "图文发布节点没有接到任何触发上，永远不会跑"})
    gens = [nid for nid, n in by_id.items() if n["type"] == "generate.video"]
    below_gen = _reachable(down, gens)
    for nid, n in by_id.items():
        if n["type"] == "publish.accounts" and nid not in below_gen:
            errors.append({"node": nid, "message": "发布节点要接在某个视频生成节点下游"})
    return errors


def _reachable(down: dict[str, list[str]], starts: list[str]) -> set[str]:
    seen: set[str] = set()
    q = deque(starts)
    while q:
        nid = q.popleft()
        if nid in seen:
            continue
        seen.add(nid)
        q.extend(down.get(nid, []))
    return seen


def _adjacency(graph: dict) -> tuple[dict[str, dict], dict[str, list[str]], dict[str, list[str]]]:
    by_id = {n["id"]: n for n in graph.get("nodes") or []}
    down: dict[str, list[str]] = {nid: [] for nid in by_id}
    up: dict[str, list[str]] = {nid: [] for nid in by_id}
    for e in graph.get("edges") or []:
        if e["from"] in by_id and e["to"] in by_id:
            down[e["from"]].append(e["to"])
            up[e["to"]].append(e["from"])
    return by_id, down, up


def starter_graph() -> dict:
    """新建管线的起手图：手动触发 → 文件夹 → 视频生成 → 确认(auto) → 发布(空)。

    一条完整、合法的链：用户只要在「文件夹」节点里选个文件夹、在「发布」里勾平台，就能跑；
    要换素材来源，把文件夹节点删掉、接别的素材节点就行。文件夹没选时跑一次什么也不排。
    """
    return normalize({
        "nodes": [
            {"id": "n1", "type": "trigger.manual"},
            {"id": "n2", "type": "source.folder"},  # 文件夹留空：没选之前跑一次什么也不排
            {"id": "n3", "type": "generate.video"},
            {"id": "n4", "type": "review.gate", "config": {"mode": "auto"}},
            {"id": "n5", "type": "publish.accounts", "config": {"targets": {}}},
        ],
        "edges": [
            {"from": "n1", "to": "n2"}, {"from": "n2", "to": "n3"},
            {"from": "n3", "to": "n4"}, {"from": "n4", "to": "n5"},
        ],
    })


# ---------------------------------------------------------------------------
# 设置快照


def options_snapshot(pipe_id: int, graph: dict, gen_id: str) -> dict:
    """generate 节点往下能走到的 review / publish 决定这条任务的 options（docs/flows.md「一次运行」3）。

    * 发布目标：能走到的所有 publish 节点的并集（同一个平台两个节点给了不同的号，后读到的为准）；
    * 能走到的 review 里有一个是 manual 就不自动上传（平台和号照样记着，稿件台「通过」时预选）；
    * 没有 publish：auto_upload=false、upload_platforms=[]。
    * engine=follow、模板和画面方向留空时**不写进快照**：认领那一刻按设置里的值走（job_options）。
    * models：节点里填了的模型（留空的不写；一个都没填就整个不写）。不按引擎筛：
      follow 认领时才定引擎，两边的都带上，引擎只认自己那几个键。
    """
    by_id, down, _up = _adjacency(graph)
    gen = by_id[gen_id]
    cfg = {**_defaults("generate.video"), **(gen.get("config") or {})}
    below = _reachable(down, [gen_id]) - {gen_id}
    manual = any(
        by_id[n]["type"] == "review.gate" and (by_id[n].get("config") or {}).get("mode", "auto") == "manual"
        for n in below
    )
    accounts: dict[str, str] = {}
    for n in sorted(below):
        if by_id[n]["type"] == "publish.accounts":
            for plat, acc in ((by_id[n].get("config") or {}).get("targets") or {}).items():
                if plat in PLATFORMS and isinstance(acc, str):
                    accounts[plat] = acc
    platforms = [p for p in createhub.UPLOAD_PLATFORMS if p in accounts]
    out: dict[str, Any] = {
        "pipeline_id": pipe_id,
        "screenshots": bool(cfg.get("screenshots", True)),
        "brief": str(cfg.get("brief") or "").strip(),
        "auto_upload": bool(platforms) and not manual,
        "upload_platforms": platforms,
        "accounts": {p: accounts[p] for p in platforms},
    }
    if cfg.get("engine") in ("legacy", "beatreel"):
        out["engine"] = cfg["engine"]
    if str(cfg.get("template") or "").strip():
        out["beatreel_template"] = str(cfg["template"]).strip()
    if cfg.get("aspect") in ("9:16", "16:9"):
        out["beatreel_aspect"] = cfg["aspect"]
    models = {k: str(cfg.get(f) or "").strip() for k, f in MODEL_FIELDS.items()}
    models = {k: v for k, v in models.items() if v}
    if models:
        out["models"] = models
    return out


# ---------------------------------------------------------------------------
# 一次运行


class _Ctx:
    def __init__(self, db: Session, pipe: VideoPipeline, conf: dict, tz, now: datetime, context: dict):
        self.db, self.pipe, self.conf, self.tz, self.now, self.context = db, pipe, conf, tz, now, context

    @property
    def local_now(self) -> datetime:
        return self.now.astimezone(self.tz)

    def midnight_utc(self) -> datetime:
        ln = self.local_now
        return ln.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _report_for(ctx: _Ctx) -> DailyReport | None:
    """触发带来的那份日报；没有（手动、定时）就用最新一份生成好的。"""
    day = ctx.context.get("report_date")
    if day:
        try:
            d = date.fromisoformat(str(day))
        except ValueError:
            d = None
        if d is not None:
            r = ctx.db.execute(select(DailyReport).where(DailyReport.report_date == d)).scalar_one_or_none()
            if r is not None and r.status == ReportStatus.ready:
                return r
    return ctx.db.execute(
        select(DailyReport)
        .where(DailyReport.status == ReportStatus.ready)
        .order_by(DailyReport.report_date.desc())
        .limit(1)
    ).scalar_one_or_none()


def _entry_item(db: Session, entry: Entry, note: str = "", source: str | None = None) -> dict:
    feed = db.get(Feed, entry.feed_id)
    return {
        "kind": "material", "key": f"entry:{entry.id}", "entry_id": entry.id,
        "title": entry.title or entry.title_translated or "(无标题)",
        "source": source or (feed.title if feed else ""),
        "note": note or (entry.summary or "")[:300],
        "url": entry.url,
    }


def _src_report_daily(ctx: _Ctx, cfg: dict, msgs: list[str]) -> list[dict]:
    r = _report_for(ctx)
    if r is None:
        msgs.append("还没有生成好的日报")
        return []
    day = r.report_date
    return [{
        "kind": "daily", "key": f"daily:{day.isoformat()}", "day": day.isoformat(),
        "title": f"每日日报 {day.isoformat()}", "source": "InfoHub 每日日报", "note": "",
    }]


def _src_report_items(ctx: _Ctx, cfg: dict, msgs: list[str]) -> list[dict]:
    r = _report_for(ctx)
    if r is None:
        msgs.append("还没有生成好的日报")
        return []
    try:
        payload = json.loads(r.payload or "{}")
    except ValueError:
        msgs.append(f"{r.report_date} 的日报内容读不了")
        return []
    out = []
    dropped = 0
    for item in createhub._report_items(payload):
        entry = ctx.db.get(Entry, item["entry_id"])
        # 被清理掉的条目、没有原文链接的（写稿第一步就是抓原文）不算：和老的自动挑选一样。
        if entry is None or not entry.url:
            dropped += 1
            continue
        out.append(_entry_item(ctx.db, entry, note=str(item.get("note") or ""), source=str(item.get("source") or "") or None))
        out[-1]["title"] = str(item.get("title") or out[-1]["title"])
    msgs.append(f"{r.report_date} 的日报" + (f"（{dropped} 条没有原文或已清理，不算）" if dropped else ""))
    return out


def _src_starred(ctx: _Ctx, cfg: dict, msgs: list[str]) -> list[dict]:
    eid = ctx.context.get("entry_id")
    if eid is not None:
        try:
            entry = ctx.db.get(Entry, int(eid))
        except (TypeError, ValueError):
            entry = None
        if entry is None:
            msgs.append(f"收藏的那篇（{eid}）不在了")
            return []
        return [_entry_item(ctx.db, entry)]
    days = max(int(cfg.get("lookback_days") or 0), 0)
    cutoff = ctx.now - timedelta(days=days)
    done = select(CreateTask.entry_id).where(
        CreateTask.kind == CreateTaskKind.material, CreateTask.entry_id.is_not(None)
    )
    rows = ctx.db.execute(
        select(Entry)
        .where(Entry.is_starred.is_(True), Entry.published_at >= cutoff, Entry.id.not_in(done))
        .order_by(Entry.published_at.desc())
        .limit(50)
    ).scalars()
    return [_entry_item(ctx.db, e) for e in rows]


def _src_tutorial_library(ctx: _Ctx, cfg: dict, msgs: list[str]) -> list[dict]:
    library = createhub.load_tutorial_library()
    if not library:
        msgs.append("教程库索引是空的或读不到")
        return []
    taken = set(
        ctx.db.execute(select(CreateTask.slug).where(CreateTask.kind == CreateTaskKind.tutorial)).scalars()
    )
    out = []
    for item in library:
        slug = createhub.slug_for_tutorial(str(item["key"]))
        if slug in taken:
            continue
        out.append({
            "kind": "tutorial", "key": slug, "slug": slug, "item": item,
            "title": str(item.get("title") or ""), "source": str(item.get("source") or ""),
            "note": " ".join(str(item.get(k) or "") for k in ("part", "chapter", "section")),
        })
    return out


# tuoken 的内容目录（只读挂载）：教程/<日期>/<编号-标题>/ 是写好的教程稿，topics.md 是选题池。
TUOKEN_DATA = FILE_ROOTS["tuoken"][1]
TOPIC_LINE_RE = re.compile(r"^\s*-\s*\[( |x|X)\]\s*(.+?)\s*$")
TOPIC_DOC_RE = re.compile(r"^(.*?)[（(]([^）)]*)[）)]\s*$")
TOPICS_LOW = 9


def _short_hash(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:10]


def _tutorial_drafts() -> list[dict]:
    """写好、还停在 drafted、没交给过视频管线的教程稿，老的在前。"""
    out = []
    for st_path in sorted((TUOKEN_DATA / "教程").glob("*/*/status.json")):
        try:
            st = json.loads(st_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        d = st_path.parent
        if (
            not isinstance(st, dict) or st.get("state") != "drafted" or st.get("交给")
            or st.get("类型") not in (None, "", "教程") or not (d / "tutorial.md").is_file()
        ):
            continue
        out.append({"rel": f"{d.parent.name}/{d.name}", "title": str(st.get("title") or d.name),
                    "topic": str(st.get("topic") or "")})
    return out


def _tutorial_topics() -> tuple[list[dict], int]:
    """选题池里没打勾的题（按池子里的顺序），和没打勾的总数。"""
    try:
        lines = (TUOKEN_DATA / "topics.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return [], 0
    out = []
    for line in lines:
        m = TOPIC_LINE_RE.match(line)
        if not m or m.group(1).lower() == "x":
            continue
        text = m.group(2)
        g = TOPIC_DOC_RE.match(text)
        out.append({"text": text, "title": (g.group(1) if g else text).strip(), "doc": g.group(2).strip() if g else None})
    return out, len(out)


def _ask_topics_refill(ctx: _Ctx, msgs: list[str]) -> None:
    """池子快空了：让宿主机的工作台助手补一批题（tuoken topics.mjs，要调 pi）。一天最多请一次。"""
    today = ctx.midnight_utc()
    asked = ctx.db.execute(
        select(OpsRequest.id).where(OpsRequest.action == "tutorial_topics_refill", OpsRequest.created_at >= today)
    ).first()
    if asked is None:
        ctx.db.add(OpsRequest(action="tutorial_topics_refill", payload="{}", status="pending"))
        msgs.append(f"选题池不到 {TOPICS_LOW} 个题，已让工作台助手补一批")


def _src_tutorial_topics(ctx: _Ctx, cfg: dict, msgs: list[str]) -> list[dict]:
    if not (TUOKEN_DATA / "topics.md").exists():
        raise RuntimeError(f"读不到选题池（{TUOKEN_DATA}/topics.md）：api/worker 没挂 tuoken 内容目录？")
    taken = set(
        ctx.db.execute(select(CreateTask.slug).where(CreateTask.kind == CreateTaskKind.tutorial)).scalars()
    )
    out: list[dict] = []
    drafts = _tutorial_drafts()
    written = {d["topic"] for d in drafts if d["topic"]}
    if cfg.get("use_drafts", True):
        for d in drafts:
            key = f"d{_short_hash(d['rel'])}"
            slug = createhub.slug_for_tutorial(key)
            if slug in taken:
                continue
            item = {"key": key, "title": d["title"], "source": "WorkBuddy 教程写作（写好的稿）", "draft": d["rel"]}
            out.append({"kind": "tutorial", "key": slug, "slug": slug, "item": item,
                        "title": d["title"], "source": item["source"], "note": d["rel"]})
    topics, free = _tutorial_topics()
    for t in topics:
        if t["title"] in written:  # 写过、稿子还在看板上：上面那段会出它，别再写一遍
            continue
        key = f"t{_short_hash(t['title'])}"
        slug = createhub.slug_for_tutorial(key)
        if slug in taken:
            continue
        item = {"key": key, "title": t["title"], "source": "WorkBuddy 教程写作（选题池）",
                "topic": t["title"], "topic_text": t["text"], "doc": t["doc"]}
        out.append({"kind": "tutorial", "key": slug, "slug": slug, "item": item,
                    "title": t["title"], "source": item["source"], "note": t["doc"] or ""})
    if free < TOPICS_LOW:
        _ask_topics_refill(ctx, msgs)
    return out


def _src_folder(ctx: _Ctx, cfg: dict, msgs: list[str]) -> list[dict]:
    fo = cfg.get("folder") or {}
    root, path = str(fo.get("root") or ""), _norm_path(str(fo.get("path") or ""))
    d, problem = pipelines.folder_of(root, path)
    if not root:
        raise RuntimeError("还没选文件夹：在这个节点里选一个")
    if d is None:
        raise RuntimeError(problem or "文件夹不在了")
    items = pipelines.items_in(d, path)
    slugs = [createhub.slug_for_file(root, i["path"]) for i in items]
    taken = set(
        ctx.db.execute(select(CreateTask.slug).where(CreateTask.slug.in_(slugs))).scalars()
    ) if slugs else set()
    out = []
    for i, slug in zip(items, slugs):
        if slug in taken:
            continue
        out.append({"kind": "file", "key": slug, "slug": slug, "root": root, "path": i["path"],
                    "title": i["title"], "source": "", "note": i["name"]})
    return out


SOURCES: dict[str, Callable[[_Ctx, dict, list[str]], list[dict]]] = {
    "source.report_daily": _src_report_daily,
    "source.report_items": _src_report_items,
    "source.starred": _src_starred,
    "source.tutorial_library": _src_tutorial_library,
    "source.tutorial_topics": _src_tutorial_topics,
    "source.folder": _src_folder,
}


def _words(raw: str) -> list[str]:
    return [w.strip().lower() for w in str(raw or "").replace("，", ",").split(",") if w.strip()]


def _haystack(item: dict) -> str:
    return " ".join(str(item.get(k) or "") for k in ("title", "source", "note")).lower()


def _f_keywords(ctx: _Ctx, cfg: dict, items: list[dict], msgs: list[str]) -> list[dict]:
    inc, exc = _words(cfg.get("include")), _words(cfg.get("exclude"))
    out = []
    for it in items:
        h = _haystack(it)
        if inc and not any(w in h for w in inc):
            continue
        if exc and any(w in h for w in exc):
            continue
        out.append(it)
    return out


def _f_limit(ctx: _Ctx, cfg: dict, items: list[dict], msgs: list[str]) -> list[dict]:
    return items[: max(int(cfg.get("count") or 0), 0)]


def _f_daily_quota(ctx: _Ctx, cfg: dict, items: list[dict], msgs: list[str]) -> list[dict]:
    per_day = max(int(cfg.get("per_day") or 0), 0)
    today = ctx.db.scalar(
        select(func.count(CreateTask.id)).where(
            CreateTask.pipeline_id == ctx.pipe.id, CreateTask.requested_at >= ctx.midnight_utc()
        )
    ) or 0
    room = max(per_day - today, 0)
    msgs.append(f"今天已排 {today} 条，还能排 {room} 条")
    return items[:room]


AI_PICK_SYSTEM = """你在帮用户从一批候选素材里挑几条做成短视频。按用户的挑选要求挑，宁缺毋滥：
没有合适的就少挑或不挑。只输出 JSON：{"pick": [候选编号, ...], "reason": "一两句话"}"""
AI_PICK_MAX = 60


def _f_ai_pick(ctx: _Ctx, cfg: dict, items: list[dict], msgs: list[str]) -> list[dict]:
    count = max(int(cfg.get("count") or 0), 0)
    if count == 0 or not items:
        return []
    cands = items[:AI_PICK_MAX]
    lines = [f"挑选要求：{str(cfg.get('instruction') or '').strip() or '挑最值得做成短视频的'}",
             f"最多挑 {count} 条。", "", "候选："]
    for i, it in enumerate(cands, 1):
        note = str(it.get("note") or "").replace("\n", " ")[:200]
        lines.append(f"{i}. {it.get('title') or ''}（{it.get('source') or ''}）{(' —— ' + note) if note else ''}")
    # 用痛点打分那个模型：便宜、确认能通（默认 ai_model 在 nai 网关上没渠道，见 api/pipelines.py）。
    raw = llm.chat(
        [{"role": "system", "content": AI_PICK_SYSTEM}, {"role": "user", "content": "\n".join(lines)}],
        ctx.conf, model_key="pain_model", temperature=0.1, timeout=120.0,
    )
    data = llm.parse_json(raw)
    picks = data.get("pick") if isinstance(data, dict) else data
    if not isinstance(picks, list):
        raise llm.LLMUnavailable(f"AI 返回的不是编号列表：{str(raw)[:200]}")
    out, seen = [], set()
    for p in picks:
        try:
            idx = int(p)
        except (TypeError, ValueError):
            continue
        if 1 <= idx <= len(cands) and idx not in seen:
            seen.add(idx)
            out.append(cands[idx - 1])
        if len(out) >= count:
            break
    if isinstance(data, dict) and data.get("reason"):
        msgs.append("AI：" + str(data["reason"])[:200])
    return out


FILTERS: dict[str, Callable[[_Ctx, dict, list[dict], list[str]], list[dict]]] = {
    "filter.keywords": _f_keywords,
    "filter.limit": _f_limit,
    "filter.daily_quota": _f_daily_quota,
    "filter.ai_pick": _f_ai_pick,
}


def _existing(db: Session, item: dict) -> CreateTask | None:
    """按 enqueue_* 自己认的那个键查：素材按 entry_id、日报按日期、其余按 slug。"""
    kind = item["kind"]
    if kind == "material":
        stmt = select(CreateTask).where(
            CreateTask.kind == CreateTaskKind.material, CreateTask.entry_id == item["entry_id"]
        )
    elif kind == "daily":
        stmt = select(CreateTask).where(
            CreateTask.kind == CreateTaskKind.daily, CreateTask.report_date == date.fromisoformat(item["day"])
        )
    else:
        stmt = select(CreateTask).where(CreateTask.slug == item["slug"])
    return db.execute(stmt.limit(1)).scalar_one_or_none()


def _enqueue(ctx: _Ctx, item: dict, origin: str, brief: str) -> tuple[CreateTask | None, bool]:
    db = ctx.db
    kind = item["kind"]
    if kind == "material":
        entry = db.get(Entry, item["entry_id"])
        if entry is None:
            return None, False
        return createhub.enqueue_material(db, entry, origin=origin)
    if kind == "daily":
        return createhub.enqueue_daily(db, date.fromisoformat(item["day"]), origin=origin)
    if kind == "tutorial":
        return createhub.enqueue_tutorial(db, item["item"], origin=origin)
    if kind == "file":
        return createhub.enqueue_file(
            db, item["root"], item["path"], title=item["title"], brief=brief, origin=origin,
            source=f"管线 · {ctx.pipe.name}"[:200],
        )
    raise ValueError(f"不认识的素材类型：{kind}")


def _generate(ctx: _Ctx, graph: dict, nid: str, items: list[dict], msgs: list[str], task_ids: list[int]) -> list[dict]:
    opts = options_snapshot(ctx.pipe.id, graph, nid)
    origin = f"pipe:{ctx.pipe.id}"
    out: list[dict] = []
    skipped = 0
    for item in items:
        if _existing(ctx.db, item) is not None:
            skipped += 1
            continue
        try:
            # 每条一个保存点：一条撞了唯一约束（和别的请求同时排同一条）不连累这一轮已经排好的。
            with ctx.db.begin_nested():
                task, created = _enqueue(ctx, item, origin, opts.get("brief") or "")
                if task is None or not created:
                    skipped += 1
                    continue
                task.pipeline_id = ctx.pipe.id
                task.options = json.dumps(opts, ensure_ascii=False)
                ctx.db.flush()
        except Exception as exc:  # noqa: BLE001 -- 一条排不进去不影响别的
            logger.warning("pipeline %s: could not enqueue %s: %s", ctx.pipe.id, item.get("key"), exc)
            msgs.append(f"「{str(item.get('title'))[:30]}」没排进去：{exc}"[:200])
            continue
        task_ids.append(task.id)
        out.append({"task_id": task.id, "title": task.title})
    if skipped:
        msgs.append(f"{skipped} 条已经有任务了，跳过")
    return out


def execute(
    db: Session,
    pipe: VideoPipeline,
    trigger_node: str | None,
    context: dict | None = None,
    *,
    conf: dict | None = None,
    tz=None,
    now: datetime | None = None,
) -> dict:
    """跑一次：从 trigger_node（None = 每个触发节点）沿连线往下走。返回 {status, log, task_ids, summary}。

    一个节点出错只记在它自己身上、它往下没有输出；别的分支照跑。有节点出错整次算 failed
    （排进去的任务照样留着，task_ids 里有）。调用方负责提交。
    """
    conf = conf if conf is not None else runtime_settings.load(db)
    tz = tz or reports.get_tz(str(conf.get("report_timezone") or ""))
    now = now or datetime.now(timezone.utc)
    graph = load_graph(pipe.graph)
    if graph is None:
        return {"status": "failed", "log": {}, "task_ids": [], "summary": "这条管线还没有图"}
    errs = validate(graph)
    if errs:
        return {"status": "failed", "log": {}, "task_ids": [],
                "summary": "图不合法：" + "；".join(e["message"] for e in errs[:3])}
    graph = normalize(graph)
    by_id, down, up = _adjacency(graph)
    if trigger_node is None:
        starts = [nid for nid, n in by_id.items() if TYPES[n["type"]]["category"] == "trigger"]
    elif trigger_node in by_id and TYPES[by_id[trigger_node]["type"]]["category"] == "trigger":
        starts = [trigger_node]
    else:
        return {"status": "failed", "log": {}, "task_ids": [], "summary": f"触发节点 {trigger_node} 不在图里了"}

    ctx = _Ctx(db, pipe, conf, tz, now, context or {})
    active = _reachable(down, starts)
    # 拓扑序（只排这次走得到的节点）。
    indeg = {nid: sum(1 for u in up[nid] if u in active) for nid in active}
    q = deque(nid for nid in by_id if nid in active and indeg[nid] == 0)
    order: list[str] = []
    while q:
        nid = q.popleft()
        order.append(nid)
        for b in down[nid]:
            if b in active:
                indeg[b] -= 1
                if indeg[b] == 0:
                    q.append(b)

    outputs: dict[str, Any] = {}
    log: dict[str, dict] = {}
    task_ids: list[int] = []
    article_ids: list[int] = []
    failed = False
    for nid in order:
        node = by_id[nid]
        ntype, cfg = node["type"], node["config"]
        cat = TYPES[ntype]["category"]
        msgs: list[str] = []
        entry = {"in": 0, "out": 0, "msgs": msgs, "error": None}
        log[nid] = entry
        if cat == "trigger":
            outputs[nid] = nid in starts
            entry["out"] = 1 if outputs[nid] else 0
            continue
        ups = [u for u in up[nid] if u in active]
        try:
            if cat == "source":
                fired = any(outputs.get(u) for u in ups)
                entry["in"] = 1 if fired else 0
                outputs[nid] = SOURCES[ntype](ctx, cfg, msgs) if fired else []
            else:
                # 汇合：上游的素材取并集（按 key 去重，保留先到的顺序）。
                merged: list[dict] = []
                seen: set[str] = set()
                for u in ups:
                    for it in outputs.get(u) or []:
                        k = it.get("key") or str(it.get("task_id"))
                        if k not in seen:
                            seen.add(k)
                            merged.append(it)
                entry["in"] = len(merged)
                if cat == "filter":
                    outputs[nid] = FILTERS[ntype](ctx, cfg, merged, msgs) if merged else []
                elif cat == "generate":
                    outputs[nid] = _generate(ctx, graph, nid, merged, msgs, task_ids) if merged else []
                elif ntype == "publish.article":
                    outputs[nid] = article_flow.run_node(db, pipe, conf, nid, cfg, merged, msgs, article_ids) if merged else []
                else:  # review / publish：选项已经在 generate 时写进任务快照，这里只数数。
                    outputs[nid] = merged
        except Exception as exc:  # noqa: BLE001 -- 一个节点坏了不拖垮整次运行
            logger.warning("pipeline %s node %s (%s) failed: %s", pipe.id, nid, ntype, exc)
            entry["error"] = str(exc)[:500]
            outputs[nid] = []
            failed = True
        out = outputs.get(nid)
        entry["out"] = len(out) if isinstance(out, list) else 0

    n = len(task_ids)
    summary = f"排了 {n} 条视频" if n else "没有排新视频"
    if article_ids:
        summary = (f"排了 {n} 条视频，" if n else "") + f"排了 {len(article_ids)} 篇图文"
    errors = [f"{by_id[k].get('label') or TYPES[by_id[k]['type']]['label']}：{v['error']}" for k, v in log.items() if v["error"]]
    if errors:
        summary += "；出错：" + "；".join(errors)[:300]
    return {"status": "failed" if failed else "done", "log": log, "task_ids": task_ids, "summary": summary}


# ---------------------------------------------------------------------------
# 运行记录


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_run(db: Session, pipe: VideoPipeline, trigger_node: str | None, kind: str, context: dict | None) -> PipelineRun:
    run = PipelineRun(
        pipeline_id=pipe.id, trigger_node=trigger_node, trigger_kind=kind,
        context=json.dumps(context or {}, ensure_ascii=False), status="pending",
    )
    db.add(run)
    db.flush()
    return run


def apply_run(db: Session, run: PipelineRun, pipe: VideoPipeline | None, *, conf=None, tz=None, now=None) -> PipelineRun:
    """执行一条运行记录并把结果写回它。调用方负责提交。"""
    run.status = "running"
    run.started_at = _now()
    if pipe is None:
        res = {"status": "failed", "log": {}, "task_ids": [], "summary": "管线已经删了"}
    elif not pipe.enabled and run.trigger_kind != "manual":
        # 事件记下之后、worker 跑之前管线被关了：开关说了算，不排（手动跑是人点的，关着也跑）。
        res = {"status": "done", "log": {}, "task_ids": [], "summary": "管线已关，没跑"}
    else:
        try:
            ctx = json.loads(run.context or "{}")
        except ValueError:
            ctx = {}
        res = execute(db, pipe, run.trigger_node, ctx if isinstance(ctx, dict) else {}, conf=conf, tz=tz, now=now)
    run.status = res["status"]
    run.log = json.dumps(res["log"], ensure_ascii=False)
    run.task_ids = json.dumps(res["task_ids"])
    run.summary = res["summary"][:1000]
    run.finished_at = _now()
    return run


def run_out(run: PipelineRun) -> dict:
    def j(raw, default):
        try:
            v = json.loads(raw) if raw else default
        except ValueError:
            return default
        return v if isinstance(v, type(default)) else default

    return {
        "id": run.id,
        "pipeline_id": run.pipeline_id,
        "trigger_node": run.trigger_node,
        "trigger_kind": run.trigger_kind,
        "context": j(run.context, {}),
        "status": run.status,
        "log": j(run.log, {}),
        "task_ids": j(run.task_ids, []),
        "summary": run.summary or "",
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def last_run(db: Session, pipe_id: int) -> PipelineRun | None:
    return db.execute(
        select(PipelineRun).where(PipelineRun.pipeline_id == pipe_id).order_by(PipelineRun.id.desc()).limit(1)
    ).scalar_one_or_none()


def has_node(graph: dict | None, ntype: str) -> bool:
    return bool(graph) and any(n.get("type") == ntype for n in graph.get("nodes") or [])


# ---------------------------------------------------------------------------
# 触发


def _flow_pipes(db: Session) -> list[tuple[VideoPipeline, dict]]:
    out = []
    rows = db.execute(
        select(VideoPipeline)
        .where(VideoPipeline.enabled.is_(True), VideoPipeline.graph.is_not(None))
        .order_by(VideoPipeline.id)
    ).scalars()
    for p in rows:
        g = load_graph(p.graph)
        if g is not None:
            out.append((p, g))
    return out


def record_event(db: Session, kind: str, context: dict) -> list[PipelineRun]:
    """日报生成完（kind=report）、收藏一篇（kind=star）：给每条开着、有这种触发的管线记一条 pending 运行。

    只写一行，不跑：那个请求不该等出片排队、更不该等 AI 挑选。worker 一分钟内执行（run_pending）。
    """
    ntype = f"trigger.{kind}"
    runs = []
    for p, g in _flow_pipes(db):
        for n in g.get("nodes") or []:
            if n.get("type") == ntype:
                runs.append(new_run(db, p, n.get("id"), kind, context))
    return runs


def _parse_time(raw: Any) -> dtime:
    m = TIME_RE.fullmatch(str(raw or ""))
    return dtime(int(m.group(1)), int(m.group(2))) if m else dtime(8, 0)


def schedule_due(cfg: dict, local_now: datetime) -> bool:
    """今天这个定时节点该不该跑（不看今天跑没跑过）。"""
    days = cfg.get("days") or "每天"
    wd = local_now.weekday()
    if days == "工作日" and wd >= 5:
        return False
    if days == "周末" and wd < 5:
        return False
    return local_now.time() >= _parse_time(cfg.get("time"))


def _last_fired(p: VideoPipeline) -> dict:
    try:
        v = json.loads(p.last_fired or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def schedule_pass(db: Session, conf: dict, tz, now: datetime | None = None) -> list[PipelineRun]:
    """过了点、今天还没跑过的定时节点各记一条运行，同时把 last_fired 记成今天。调用方负责提交。

    「今天」按日报时区（北京时间）。错过了（worker 停了一阵）当天再起来会补跑一次，第二天不补前一天的。
    """
    now = now or datetime.now(timezone.utc)
    local_now = now.astimezone(tz)
    today = local_now.date().isoformat()
    runs = []
    for p, g in _flow_pipes(db):
        fired = _last_fired(p)
        changed = False
        for n in g.get("nodes") or []:
            if n.get("type") != "trigger.schedule":
                continue
            nid = n.get("id")
            cfg = {**_defaults("trigger.schedule"), **(n.get("config") or {})}
            if fired.get(nid) == today or not schedule_due(cfg, local_now):
                continue
            fired[nid] = today
            changed = True
            runs.append(new_run(db, p, nid, "schedule", {"date": today}))
        if changed:
            p.last_fired = json.dumps(fired, ensure_ascii=False)
    return runs


def run_pending(session_scope, *, limit: int = 20, now: datetime | None = None) -> list[dict]:
    """把 pending 的运行一条一条执行掉（最老的先），每条一个会话。返回 [{id, status, summary}]。

    一条出错——哪怕是数据库错误——只把它自己记成 failed，接着跑下一条；worker 不会因此停。
    """
    done: list[dict] = []
    for _ in range(limit):
        with session_scope() as db:
            run = db.execute(
                select(PipelineRun).where(PipelineRun.status == "pending").order_by(PipelineRun.id).limit(1)
            ).scalar_one_or_none()
            if run is None:
                break
            run_id = run.id
            run.status = "running"
            run.started_at = _now()
        try:
            with session_scope() as db:
                run = db.get(PipelineRun, run_id)
                pipe = db.get(VideoPipeline, run.pipeline_id)
                apply_run(db, run, pipe, now=now)
                done.append({"id": run.id, "pipeline_id": run.pipeline_id, "status": run.status, "summary": run.summary})
        except Exception as exc:  # noqa: BLE001
            logger.exception("pipeline run %s crashed", run_id)
            with session_scope() as db:
                run = db.get(PipelineRun, run_id)
                if run is not None:
                    run.status = "failed"
                    run.summary = f"运行崩了：{exc}"[:1000]
                    run.finished_at = _now()
            done.append({"id": run_id, "status": "failed", "summary": str(exc)[:200]})
    return done


def fail_stale_running(db: Session) -> int:
    """worker 起来时：还挂着 running 的运行是上一个 worker 跑到一半死掉留下的，记成失败。"""
    rows = list(db.execute(select(PipelineRun).where(PipelineRun.status == "running")).scalars())
    for r in rows:
        r.status = "failed"
        r.summary = ((r.summary or "") + " worker 重启时它还没跑完").strip()[:1000]
        r.finished_at = _now()
    return len(rows)


# ---------------------------------------------------------------------------
# 系统总览（/api/system 的「流程图」）


def _node_label(n: dict) -> str:
    return n.get("label") or TYPES.get(n.get("type"), {}).get("label") or n.get("type") or ""


def _node_desc(n: dict) -> str:
    t = TYPES.get(n.get("type"), {})
    cfg = n.get("config") or {}
    ntype = n.get("type")
    if ntype == "trigger.schedule":
        return f"{cfg.get('days') or '每天'} {cfg.get('time') or '08:00'}（北京时间）跑一次"
    if ntype == "filter.limit":
        return f"每次运行只留前 {cfg.get('count')} 条"
    if ntype == "filter.daily_quota":
        return f"这条管线每天最多排 {cfg.get('per_day')} 条"
    if ntype == "filter.keywords":
        parts = []
        if cfg.get("include"):
            parts.append(f"含：{cfg['include']}")
        if cfg.get("exclude"):
            parts.append(f"不含：{cfg['exclude']}")
        return "；".join(parts) or "没设关键词，全部放行"
    if ntype == "source.folder":
        fo = cfg.get("folder") or {}
        meta = FILE_ROOTS.get(fo.get("root") or "")
        return f"「{meta[0] if meta else fo.get('root')} / {fo.get('path') or '（根目录）'}」里的子项"
    if ntype == "review.gate":
        return "出完直接发" if cfg.get("mode", "auto") == "auto" else "停在稿件台「待确认」等人看"
    if ntype == "publish.accounts":
        targets = cfg.get("targets") or {}
        if not targets:
            return "没选平台：出完不发"
        return "、".join(f"{PLATFORMS.get(p, p)}（{'AI 挑号' if a == 'ai' else '默认号' if a == 'default' else a}）"
                        for p, a in targets.items())
    if ntype == "publish.article":
        targets = cfg.get("targets") or {}
        where = "、".join(f"{ARTICLE_PLATFORMS.get(p, p)}（{'AI 挑号' if a == 'ai' else '默认号' if a == 'default' else a}）" for p, a in targets.items()) or "没选平台：不发"
        how = "AI 按素材写成文章" if cfg.get("write", "ai") == "ai" else "素材原样发"
        mode = {"draft": "存草稿", "publish": "直接发布"}.get(cfg.get("mode"), "跟设置走")
        return f"{how} → {where}；{mode}"
    if ntype == "generate.video":
        eng = {"follow": "跟设置走", "legacy": "老引擎", "beatreel": "beatreel"}.get(cfg.get("engine"), cfg.get("engine"))
        names = {"write_model": "写稿", "render_model": "成稿", "image_model": "讲解图",
                 "beatreel_llm": "分镜", "beatreel_image": "生图", "beatreel_voice": "音色"}
        picked = [f"{n} {str(cfg[k]).split('/')[-1]}" for k, n in names.items() if str(cfg.get(k) or "").strip()]
        return (f"排进视频队列（引擎：{eng}）" + (f"；模型：{'、'.join(picked)}" if picked else "")
                + (f"；要求：{str(cfg.get('brief'))[:60]}" if cfg.get("brief") else ""))
    return t.get("desc", "")


SYSTEM_LINKS = {
    # 总览上已有的模块 → 管线里的节点，只是画面上的连线（谁喂给谁）。
    "trigger.report": ("daily-report", "日报生成完"),
    "trigger.star": ("infohub-web", "收藏一篇"),
    "source.tutorial_library": ("tutorial-library", "教程库"),
    "source.tutorial_topics": ("tuoken-write", "选题池"),
    "source.folder": ("file-pick", "文件夹"),
}


def system_lanes(db: Session, existing_modules: set[str]) -> tuple[list[dict], list[dict], list[dict]]:
    """有图的管线画成流程图：(lines, modules, edges)。每条管线一行，每个节点一个模块。"""
    lines: list[dict] = []
    modules: list[dict] = []
    edges: list[dict] = []
    rows = db.execute(
        select(VideoPipeline).where(VideoPipeline.graph.is_not(None)).order_by(VideoPipeline.id)
    ).scalars()
    for p in rows:
        g = load_graph(p.graph)
        if g is None:
            continue
        lid = f"pipe-{p.id}"
        run = last_run(db, p.id)
        rlog = {}
        if run is not None and run.log:
            try:
                rlog = json.loads(run.log) or {}
            except ValueError:
                rlog = {}
        at = (run.finished_at or run.created_at) if run is not None else None
        lines.append({
            "id": lid, "name": f"管线 · {p.name}", "flow": True,
            "desc": (run.summary if run is not None and run.summary else "还没跑过"),
            "pipeline": {"id": p.id, "enabled": bool(p.enabled)},
        })
        for n in g.get("nodes") or []:
            nid, ntype = n.get("id"), n.get("type")
            mid = f"flow-{p.id}-{nid}"
            nl = rlog.get(nid) if isinstance(rlog, dict) else None
            if not p.enabled:
                status = {"state": "off", "text": "管线关着"}
            elif run is None:
                status = {"state": "unknown", "text": "还没跑过"}
            elif run.status in ("pending", "running"):
                status = {"state": "warn", "text": "正在跑" if run.status == "running" else "等着跑"}
            elif not isinstance(nl, dict):
                status = {"state": "unknown", "text": "上次没走到这里"}
            elif nl.get("error"):
                status = {"state": "error", "text": f"上次出错：{str(nl['error'])[:120]}"}
            else:
                cat = TYPES.get(ntype, {}).get("category")
                if cat == "trigger":
                    text = "上次从这里触发" if nl.get("out") else "上次不是它触发的"
                elif cat == "generate":
                    text = f"上次排了 {nl.get('out', 0)} 条"
                else:
                    text = f"上次进 {nl.get('in', 0)} 出 {nl.get('out', 0)}"
                status = {"state": "ok", "text": text}
            if at is not None:
                status["last_run"] = at.isoformat()
            modules.append({
                "id": mid, "line": lid, "name": _node_label(n), "kind": "flow",
                "icon": TYPES.get(ntype, {}).get("icon"),
                "desc": _node_desc(n),
                "status": status,
                "pipeline_id": p.id,
                "flow": {"pipeline_id": p.id, "node_id": nid, "type": ntype,
                         "config": n.get("config") or {}, "label": n.get("label") or ""},
            })
            if ntype == "generate.video" and "createhub-queue" in existing_modules:
                edges.append({"from": mid, "to": "createhub-queue", "label": "排进队列"})
            if ntype == "publish.accounts" and "dispatcher" in existing_modules:
                edges.append({"from": mid, "to": "dispatcher", "label": "交给分发器"})
            if ntype == "publish.article" and "article-publisher" in existing_modules:
                edges.append({"from": mid, "to": "article-publisher", "label": "交给图文发布"})
            link = SYSTEM_LINKS.get(ntype)
            if link and link[0] in existing_modules:
                edges.append({"from": link[0], "to": mid, "label": link[1]})
        for e in g.get("edges") or []:
            edges.append({"from": f"flow-{p.id}-{e['from']}", "to": f"flow-{p.id}-{e['to']}"})
    return lines, modules, edges
