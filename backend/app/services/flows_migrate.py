"""把五条写死的自动线迁移成节点式视频管线（2026-10-05，docs/flows.md）。

按**此刻的设置**建五条默认管线，行为不变：

* 日报视频：日报生成完 → 日报本身 → 视频生成 → 确认 → 发布。开关 = createhub_daily_auto。
* 日报挑选题：日报生成完 → 日报里的文章 → 关键词(排除 createhub_autoselect_exclude)
  → 取前几条(createhub_autoselect_per_day) → 视频生成 → 确认 → 发布。
  开关 = createhub_line_material 且 createhub_autoselect_enabled。
* 收藏出片：收藏一篇 → 收藏的文章 → 视频生成 → 确认 → 发布。开关 = createhub_line_material 且 createhub_material_on_star。
* WorkBuddy 教程：定时(日报钟点) → 教程库 → 每天限额(createhub_tutorial_per_day) → 视频生成(不截图)
  → 确认(自动上传和教程片自动上传都开着才 auto) → 发布(只抖音、快手)。开关 = createhub_tutorial_enabled。
* 每条老文件夹管线（graph 为空的行）原地换成图：定时(日报钟点) → 文件夹 → 每天限额(per_day) → 视频生成(brief)
  → 确认 → 发布。id、名字、开关不变。

确认：createhub_auto_upload 开着是 auto；发布：createhub_upload_<平台> 开着的平台，
号是 createhub_account_route == "ai" 时 "ai"，否则 "default"。

然后关掉四个旧开关（createhub_daily_auto、createhub_autoselect_enabled、createhub_material_on_star、
createhub_tutorial_enabled），旧代码路径不再排片；别的设置不动。**迁移本身不排任何任务**：
定时触发的钟点今天已经过了的，last_fired 记成今天——今天的教程片旧代码已经排过了，
新管线的「每天限额」只数自己排的，不记的话迁移当天会再排一遍。

由 worker 启动时跑一次（设置 createhub_flows_migrated 守着）。先看看会建成什么样：

    python -m app.services.flows_migrate --dry
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import VideoPipeline
from . import createhub, flows, reports, runtime_settings

logger = logging.getLogger(__name__)

FLAG = "createhub_flows_migrated"
OLD_SWITCHES = (
    "createhub_daily_auto",
    "createhub_autoselect_enabled",
    "createhub_material_on_star",
    "createhub_tutorial_enabled",
)
TUTORIAL_PLATFORMS = ("douyin", "kuaishou")

NAME_DAILY = "日报视频"
NAME_PICK = "日报挑选题"
NAME_STAR = "收藏出片"
NAME_TUTORIAL = "WorkBuddy 教程"


def _targets(conf: dict, only: tuple[str, ...] | None = None) -> dict:
    acc = "ai" if str(conf.get("createhub_account_route") or "default") == "ai" else "default"
    return {
        p: acc
        for p in createhub.UPLOAD_PLATFORMS
        if conf.get(f"createhub_upload_{p}") and (only is None or p in only)
    }


def _tail(conf: dict, *, screenshots: bool, brief: str = "", auto: bool, targets: dict) -> list[dict]:
    """视频生成 → 确认 → 发布 三个节点（id g / r / p）。"""
    return [
        {"id": "g", "type": "generate.video", "label": "",
         "config": {"engine": "follow", "template": "", "aspect": "", "brief": brief, "screenshots": screenshots}},
        {"id": "r", "type": "review.gate", "label": "", "config": {"mode": "auto" if auto else "manual"}},
        {"id": "p", "type": "publish.accounts", "label": "", "config": {"targets": targets}},
    ]


def _chain(nodes: list[dict]) -> dict:
    return flows.normalize({
        "nodes": nodes,
        "edges": [{"from": a["id"], "to": b["id"]} for a, b in zip(nodes, nodes[1:])],
    })


def default_graphs(conf: dict) -> list[dict]:
    """[{name, enabled, graph}]：四条写死的线按此刻的设置画成图。"""
    auto = bool(conf.get("createhub_auto_upload"))
    shots = bool(conf.get("createhub_screenshots", True))
    targets = _targets(conf)
    line_material = bool(conf.get("createhub_line_material", True))
    hour = int(conf.get("report_hour") or 8)
    return [
        {
            "name": NAME_DAILY,
            "enabled": bool(conf.get("createhub_daily_auto", True)),
            "graph": _chain([
                {"id": "t", "type": "trigger.report", "label": "", "config": {}},
                {"id": "s", "type": "source.report_daily", "label": "", "config": {}},
                *_tail(conf, screenshots=shots, auto=auto, targets=targets),
            ]),
        },
        {
            "name": NAME_PICK,
            "enabled": line_material and bool(conf.get("createhub_autoselect_enabled")),
            "graph": _chain([
                {"id": "t", "type": "trigger.report", "label": "", "config": {}},
                {"id": "s", "type": "source.report_items", "label": "", "config": {}},
                {"id": "k", "type": "filter.keywords", "label": "",
                 "config": {"include": "", "exclude": str(conf.get("createhub_autoselect_exclude") or "")}},
                {"id": "l", "type": "filter.limit", "label": "",
                 "config": {"count": min(max(int(conf.get("createhub_autoselect_per_day") or 0), 0), flows.MAX_COUNT)}},
                *_tail(conf, screenshots=shots, auto=auto, targets=targets),
            ]),
        },
        {
            "name": NAME_STAR,
            "enabled": line_material and bool(conf.get("createhub_material_on_star", True)),
            "graph": _chain([
                {"id": "t", "type": "trigger.star", "label": "", "config": {}},
                {"id": "s", "type": "source.starred", "label": "", "config": {}},
                *_tail(conf, screenshots=shots, auto=auto, targets=targets),
            ]),
        },
        {
            "name": NAME_TUTORIAL,
            "enabled": bool(conf.get("createhub_tutorial_enabled")),
            "graph": _chain([
                {"id": "t", "type": "trigger.schedule", "label": "",
                 "config": {"time": f"{min(max(hour, 0), 23):02d}:00", "days": "每天"}},
                {"id": "s", "type": "source.tutorial_library", "label": "", "config": {}},
                {"id": "q", "type": "filter.daily_quota", "label": "",
                 "config": {"per_day": min(max(int(conf.get("createhub_tutorial_per_day") or 0), 0), flows.MAX_COUNT)}},
                *_tail(conf, screenshots=False,
                       auto=auto and bool(conf.get("createhub_tutorial_auto_upload")),
                       targets=_targets(conf, TUTORIAL_PLATFORMS)),
            ]),
        },
    ]


def folder_graph(conf: dict, p: VideoPipeline) -> dict:
    hour = int(conf.get("report_hour") or 8)
    return _chain([
        {"id": "t", "type": "trigger.schedule", "label": "",
         "config": {"time": f"{min(max(hour, 0), 23):02d}:00", "days": "每天"}},
        {"id": "s", "type": "source.folder", "label": "", "config": {"folder": {"root": p.root, "path": p.path or ""}}},
        {"id": "q", "type": "filter.daily_quota", "label": "",
         "config": {"per_day": min(max(int(p.per_day or 1), 1), flows.MAX_COUNT)}},
        *_tail(conf, screenshots=bool(conf.get("createhub_screenshots", True)), brief=p.brief or "",
               auto=bool(conf.get("createhub_auto_upload")), targets=_targets(conf)),
    ])


def _seed_fired(graph: dict, conf: dict, now: datetime) -> str | None:
    """钟点今天已经过了的定时节点记成今天跑过（迁移当天旧代码已经排过了）。"""
    tz = reports.get_tz(str(conf.get("report_timezone") or ""))
    local_now = now.astimezone(tz)
    fired = {}
    for n in graph["nodes"]:
        if n["type"] == "trigger.schedule" and flows.schedule_due(n["config"], local_now):
            fired[n["id"]] = local_now.date().isoformat()
    return json.dumps(fired) if fired else None


def plan(db: Session, conf: dict) -> list[dict]:
    """要做的事：[{action: create|convert|skip, name, enabled, graph, id?}]。不写库。"""
    existing = {p.name for p in db.execute(select(VideoPipeline)).scalars()}
    out = []
    for d in default_graphs(conf):
        out.append({**d, "action": "skip" if d["name"] in existing else "create"})
    for p in db.execute(
        select(VideoPipeline).where(VideoPipeline.graph.is_(None)).order_by(VideoPipeline.id)
    ).scalars():
        out.append({"action": "convert", "id": p.id, "name": p.name, "enabled": bool(p.enabled),
                    "graph": folder_graph(conf, p)})
    return out


def migrate(db: Session, *, force: bool = False, now: datetime | None = None) -> list[dict] | None:
    """迁一次。已经迁过（设置里的标记）就什么都不做、返回 None。调用方负责提交。"""
    conf = runtime_settings.load(db, fresh=True)
    if conf.get(FLAG) and not force:
        return None
    now = now or datetime.now(timezone.utc)
    steps = plan(db, conf)
    for s in steps:
        errs = flows.validate(s["graph"])
        if errs:  # 自己画的图不该不合法；真不合法就别迁，留着旧开关照旧跑。
            raise ValueError(f"迁移出来的「{s['name']}」不合法：{errs}")
    for s in steps:
        graph_json = json.dumps(s["graph"], ensure_ascii=False)
        if s["action"] == "create":
            db.add(VideoPipeline(
                name=s["name"], root="", path="", per_day=1, brief="", enabled=s["enabled"],
                graph=graph_json, last_fired=_seed_fired(s["graph"], conf, now),
            ))
        elif s["action"] == "convert":
            p = db.get(VideoPipeline, s["id"])
            p.graph = graph_json
            p.last_fired = _seed_fired(s["graph"], conf, now)
    db.flush()
    runtime_settings.save(db, {**{k: False for k in OLD_SWITCHES}, FLAG: True})
    for s in steps:
        logger.info("flows migration: %s「%s」enabled=%s", s["action"], s["name"], s["enabled"])
    return steps


def main(argv: list[str]) -> int:
    from ..db import session_scope

    logging.basicConfig(level=logging.INFO)
    dry = "--dry" in argv
    with session_scope() as db:
        conf = runtime_settings.load(db, fresh=True)
        if dry:
            print(json.dumps({
                "already_migrated": bool(conf.get(FLAG)),
                "would_turn_off": [k for k in OLD_SWITCHES if conf.get(k)],
                "steps": plan(db, conf),
            }, ensure_ascii=False, indent=1))
            db.rollback()
            return 0
        steps = migrate(db, force="--force" in argv)
        print("已经迁过了（--force 再迁一次）" if steps is None else json.dumps(steps, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
