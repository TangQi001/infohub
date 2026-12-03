"""视频管线的接口：建、改图、删、手动跑一次、看运行记录、让 AI 拼一条。约定见 docs/flows.md。

2026-10-05 起管线是节点图（services/flows.py）；定时和事件触发的运行在 worker 里跑，这里只管增删改查、
手动跑和起草。还没有图的老文件夹管线（2026-10-03 那版）只保留「现在做一条」和子项列表。
任何来自请求的路径都过一遍 _inside，不让 ../ 之类的东西碰到文件系统——
AI 起草时给的路径同样当不可信输入处理：它会编出不存在的文件夹。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Response, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import PipelineRun, SocialAccount, VideoPipeline
from ..services import article_flow, flows, llm, pipelines, runtime_settings
from ..services.accounts import PLATFORMS
from ..services import user_preferences
from .auth import principal_of
from ..services.file_roots import FILE_ROOTS, FILE_SKIP

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/pipelines")


def _inside(root: Path, rel: str) -> Path:
    """root 下的相对路径 → 绝对路径，出了 root 就拒绝；点开头的段（.git 之类）也不给。

    和 api/workbench.py 里的同名函数一样，抄一份是为了两边各改各的不互相牵连。
    """
    if any(part.startswith(".") for part in Path(rel).parts):
        raise HTTPException(400, "路径不合法")
    p = (root / rel).resolve()
    if p != root.resolve() and root.resolve() not in p.parents:
        raise HTTPException(400, "路径不合法")
    return p


def _norm_path(path: str) -> str:
    """网页和 AI 给的路径：反斜杠当分隔符、去掉首尾斜杠。"""
    return (path or "").replace("\\", "/").strip().strip("/")


def _check_folder(root: str, path: str) -> str:
    """校验 (根目录, 文件夹) 并返回规范化后的相对路径（"" = 根目录本身）。"""
    item = FILE_ROOTS.get(root)
    if item is None:
        raise HTTPException(400, "没有这个根目录")
    base = item[1]
    if not base.is_dir():
        raise HTTPException(400, f"「{item[0]}」没有挂进来（服务器 .env 里没配这个目录）")
    rel = _norm_path(path)
    d = _inside(base, rel) if rel else base.resolve()
    if not d.is_dir():
        raise HTTPException(400, "这个文件夹不存在")
    out = d.relative_to(base.resolve()).as_posix()
    return "" if out == "." else out


def _get(db: Session, pipe_id: int, request: Request) -> VideoPipeline:
    p = db.get(VideoPipeline, pipe_id)
    if p is None or (not principal_of(request).is_admin and p.owner_id != principal_of(request).user_id):
        raise HTTPException(404, "没有这条管线")
    return p


class GraphBody(BaseModel):
    graph: dict


class PipelineIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    graph: dict | None = None
    # 新建默认关着：开了就会花钱出片，得人看过再开。
    enabled: bool = False


class PipelinePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    enabled: bool | None = None


def _checked_graph(graph: dict) -> dict:
    """校验通过就返回规范化后的图；不通过 400，detail = {message, errors: [{node, message}]}。"""
    errors = flows.validate(graph)
    if errors:
        raise HTTPException(400, {"message": "图有问题：" + errors[0]["message"], "errors": errors})
    return flows.normalize(graph)


def _out(db: Session, p: VideoPipeline) -> dict:
    run = flows.last_run(db, p.id)
    out = {
        "id": p.id,
        "owner_id": p.owner_id,
        "name": p.name,
        "enabled": bool(p.enabled),
        "graph": flows.load_graph(p.graph),
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        "last_run": None if run is None else {
            "id": run.id,
            "at": (run.finished_at or run.created_at).isoformat() if (run.finished_at or run.created_at) else None,
            "status": run.status,
            "summary": run.summary or "",
        },
        # 还没有图的老文件夹管线（2026-10-03 那版）：worker 照旧按 root/path/per_day 排，迁移后应该没有。
        "legacy": p.graph is None,
    }
    if p.graph is None:
        out["folder"] = {"root": p.root, "path": p.path, "per_day": p.per_day, "brief": p.brief or ""}
    return out


@router.get("/node-types")
def node_types(request: Request) -> list[dict]:
    return [t for t in flows.NODE_TYPES if principal_of(request).is_admin or t['type'] in user_preferences.MEMBER_NODES]


@router.post("/validate")
def validate_graph(body: GraphBody) -> dict:
    errors = flows.validate(body.graph)
    return {"ok": not errors, "errors": errors}


@router.get("")
def list_pipelines(request: Request, db: Session = Depends(get_db)) -> list[dict]:
    stmt = select(VideoPipeline).order_by(VideoPipeline.id)
    principal = principal_of(request)
    if not principal.is_admin:
        stmt = stmt.where(VideoPipeline.owner_id == principal.user_id)
    rows = db.execute(stmt).scalars()
    return [_out(db, p) for p in rows]


@router.post("", status_code=201)
def create_pipeline(body: PipelineIn, request: Request, db: Session = Depends(get_db)) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "名字不能是空的")
    graph = _checked_graph(body.graph) if body.graph is not None else flows.starter_graph()
    p = VideoPipeline(
        owner_id=principal_of(request).user_id, name=name, root="", path="", per_day=1, brief="", enabled=body.enabled,
        graph=json.dumps(graph, ensure_ascii=False),
    )
    try:
        user_preferences.check_graph(db, p.owner_id, graph)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc
    db.add(p)
    db.commit()
    db.refresh(p)
    return _out(db, p)


@router.patch("/{pipe_id}")
def update_pipeline(pipe_id: int, body: PipelinePatch, request: Request, db: Session = Depends(get_db)) -> dict:
    p = _get(db, pipe_id, request)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "名字不能是空的")
        p.name = name
    if body.enabled is not None:
        p.enabled = body.enabled
    db.commit()
    db.refresh(p)
    return _out(db, p)


@router.put("/{pipe_id}/graph")
def put_graph(pipe_id: int, body: GraphBody, request: Request, db: Session = Depends(get_db)) -> dict:
    p = _get(db, pipe_id, request)
    graph = _checked_graph(body.graph)
    try:
        user_preferences.check_graph(db, p.owner_id, graph)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc
    p.graph = json.dumps(graph, ensure_ascii=False)
    # 删掉的定时节点不再记「今天跑过」；还在的照旧（改了钟点今天也不会再跑一次）。
    try:
        fired = json.loads(p.last_fired or "{}")
    except ValueError:
        fired = {}
    ids = {n["id"] for n in graph["nodes"]}
    if isinstance(fired, dict):
        fired = {k: v for k, v in fired.items() if k in ids}
        p.last_fired = json.dumps(fired) if fired else None
    db.commit()
    db.refresh(p)
    return _out(db, p)


@router.delete("/{pipe_id}", status_code=204)
def delete_pipeline(pipe_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    """删管线和它的运行记录。它排过的视频任务留着：可能正在出片，或者已经做好等着发。"""
    p = _get(db, pipe_id, request)
    db.execute(delete(PipelineRun).where(PipelineRun.pipeline_id == p.id))
    db.delete(p)
    db.commit()
    return Response(status_code=204)


@router.post("/{pipe_id}/run", status_code=201)
def run_one(pipe_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    """「现在跑一次」：从每个触发节点出发，没有事件上下文；管线关着也跑（人点的）。

    图里没有 AI 挑选节点就在这个请求里直接跑完、返回结果；有的话只记一条 pending，
    worker 一分钟内跑（AI 一次要几十秒，不让请求干等），返回的运行记录 status 是 pending。
    老文件夹管线（还没有图）照旧马上排下一条。
    """
    p = _get(db, pipe_id, request)
    if p.graph is None:
        return _legacy_run_one(db, p)
    graph = flows.load_graph(p.graph)
    errors = flows.validate(graph) if graph is not None else [{"node": None, "message": "图读不了"}]
    if errors:
        raise HTTPException(409, {"message": "图有问题，先改好再跑：" + errors[0]["message"], "errors": errors})
    run = flows.new_run(db, p, None, "manual", {})
    if not (flows.has_node(graph, "filter.ai_pick") or article_flow.has_ai_write(graph)):
        flows.apply_run(db, run, p)
    db.commit()
    db.refresh(run)
    return flows.run_out(run)


def _legacy_run_one(db: Session, p: VideoPipeline) -> dict:
    _d, problem = pipelines.folder_of(p.root, p.path)
    if problem:
        raise HTTPException(409, problem)
    nxt = pipelines.pending_items(db, p, 1)
    if not nxt:
        raise HTTPException(409, "这个文件夹里的东西都做过了（或排着）；往里放新的再来")
    task, created = pipelines.enqueue_item(db, p, nxt[0])
    db.commit()
    return {
        "task": {"id": task.id, "status": task.status.value, "slug": task.slug, "title": task.title},
        "created": created,
    }


@router.get("/{pipe_id}/runs")
def list_runs(pipe_id: int, request: Request, limit: int = Query(default=20, ge=1, le=200), db: Session = Depends(get_db)) -> list[dict]:
    _get(db, pipe_id, request)
    rows = db.execute(
        select(PipelineRun).where(PipelineRun.pipeline_id == pipe_id).order_by(PipelineRun.id.desc()).limit(limit)
    ).scalars()
    return [flows.run_out(r) for r in rows]


@router.get("/{pipe_id}/items")
def pipeline_items(pipe_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    """老文件夹管线的子项和进度（有图的管线没有这个概念，返回空）。"""
    p = _get(db, pipe_id, request)
    if p.graph is not None:
        return {"problem": None, "items": []}
    _d, problem = pipelines.folder_of(p.root, p.path)
    return {"problem": problem, "items": pipelines.items_with_status(db, p)}


# ---------------------------------------------------------------------------
# 让 AI 配一条管线：用户说一句想做什么样的视频线，模型从已有的文件夹里挑一个、写好要求。

DRAFT_TREE_LINES = 300
# 这些目录不给模型看（跟「拿什么当素材」无关，还占行数）。2026-10-09 tuoken 删了，暂时没有。
DRAFT_SKIP: set[tuple[str, str]] = set()

DRAFT_SYSTEM = """你帮用户用节点拼一条「视频管线」：触发 → 素材 → 筛选 → 视频生成 → 确认 → 发布。
你会拿到：用户的描述、所有节点类型（type、收什么流、出什么流、字段）、可选的文件夹（括号里是能做成几条视频）、各平台的账号。

规则：
- 图是 {"nodes": [{"id", "type", "label", "config"}], "edges": [{"from", "to"}]}；id 用 n1、n2……
- 连线只能从上游的「出」接到下游的「收」里有的流：run → items → videos。
- 至少一个触发；每个视频生成节点都要能从触发走到；发布节点接在视频生成（或确认）后面。
- 字段只填表里有的键；没提到的用默认值，可以不写。
- 文件夹只能从列表里挑真有的，写成 {"root": "根目录 id", "path": "相对路径"}；没有合适的就别用文件夹素材。
- 发布的 targets 是 {平台: 账号}，账号写账号 key、"default"（默认号）或 "ai"（AI 按定位挑）；用户没说发哪就留空 {}。
- 用户没说要人看过再发，确认用 manual 更稳（出完停在稿件台）。

只输出一个 JSON 对象，不要任何别的文字：
{"name": "管线名字，10 个字以内", "graph": {...}, "reason": "一两句话说为什么这么搭"}"""


def _item_count(d: Path) -> int:
    """这个文件夹当管线时能做几条：和 services/pipelines.py 的规则一致。"""
    return len(pipelines.items_in(d, ""))


def _visible_dirs(d: Path) -> list[Path]:
    try:
        children = [c for c in d.iterdir() if not c.name.startswith(".") and c.name not in FILE_SKIP]
        return sorted((c for c in children if c.is_dir()), key=lambda c: c.name.lower())
    except OSError:
        return []


def _draft_tree() -> str:
    lines: list[str] = []
    for root_id, (label, base, desc) in FILE_ROOTS.items():
        if len(lines) >= DRAFT_TREE_LINES:
            break
        if not base.is_dir():
            lines.append(f"[{root_id}] {label}：（没挂进来，不能选）")
            continue
        lines.append(f"[{root_id}] {label} —— {desc}（根目录本身 {_item_count(base)} 条）")
        for d1 in _visible_dirs(base):
            if (root_id, d1.name) in DRAFT_SKIP:
                continue
            if len(lines) >= DRAFT_TREE_LINES:
                break
            lines.append(f"  {d1.name}/ （{_item_count(d1)} 条）")
            for d2 in _visible_dirs(d1):
                if len(lines) >= DRAFT_TREE_LINES:
                    break
                lines.append(f"    {d1.name}/{d2.name}/ （{_item_count(d2)} 条）")
    if len(lines) >= DRAFT_TREE_LINES:
        lines.append("……（太多了，后面的没列）")
    return "\n".join(lines)


class DraftIn(BaseModel):
    description: str = Field(min_length=1, max_length=2000)


def _node_table() -> str:
    lines = []
    for t in flows.NODE_TYPES:
        fields = "；".join(
            f"{f['key']}({f['kind']}{'：' + '/'.join(map(str, f['choices'])) if f.get('choices') else ''}，默认 {json.dumps(f['default'], ensure_ascii=False)})"
            for f in t["fields"]
        ) or "无"
        lines.append(f"- {t['type']}（{t['label']}）收 {t['accepts'] or '无'} 出 {t['emits'] or '无'}：{t['desc']} 字段：{fields}")
    return "\n".join(lines)


def _account_table(db: Session) -> str:
    rows = db.execute(select(SocialAccount).order_by(SocialAccount.platform, SocialAccount.id)).scalars()
    lines = [f"- {a.platform}（{PLATFORMS.get(a.platform, a.platform)}）key={a.key} {a.name}"
             f"{'（默认号）' if a.is_default else ''}{' 定位：' + a.note if a.note else ''}" for a in rows
             if a.platform != "x"]  # X 是采集号，不能当发布目标
    return "\n".join(lines) or "（还没建账号：targets 的值用 default）"


def _sanitize_graph(raw) -> dict:
    """模型给的图先粗洗一遍：不认识的节点、两头不全的连线丢掉。剩下的再交给 validate 说话。"""
    if not isinstance(raw, dict):
        return {"nodes": [], "edges": []}
    nodes, ids = [], set()
    for n in raw.get("nodes") or []:
        if not isinstance(n, dict) or n.get("type") not in flows.TYPES:
            continue
        nid = str(n.get("id") or "").lower()
        if not flows.NODE_ID_RE.fullmatch(nid) or nid in ids:
            continue
        ids.add(nid)
        cfg = n.get("config") if isinstance(n.get("config"), dict) else {}
        nodes.append({"id": nid, "type": n["type"], "label": str(n.get("label") or "")[:60], "config": cfg})
    edges = []
    for e in raw.get("edges") or []:
        if isinstance(e, dict) and str(e.get("from") or "").lower() in ids and str(e.get("to") or "").lower() in ids:
            edges.append({"from": str(e["from"]).lower(), "to": str(e["to"]).lower()})
    return {"nodes": nodes, "edges": edges}


@router.post("/draft")
def draft_pipeline(body: DraftIn, db: Session = Depends(get_db)) -> dict:
    """AI 用现有节点拼一条管线，返回 {name, graph, reason, errors}。不落库，用户在流程图上看过再保存。

    errors 是这张图过不了校验的地方（和 PUT 图时一样的格式）；空列表就是能直接存。
    """
    conf = runtime_settings.load(db)
    # 只要模型能用就行：「启用 AI 摘要」管的是阅读器里的摘要按钮，痛点打分也不看它（pain.py）。
    if not llm.available(conf, "pain_model", db):
        raise HTTPException(409, "没配可用的模型（设置 → 出片引擎与模型 → AI 供应商 / 日报与 AI）；也可以不用 AI，直接在流程图上加节点")

    user = "\n\n".join([
        f"用户的描述：\n{body.description.strip()}",
        f"节点类型：\n{_node_table()}",
        f"可选的根目录和文件夹：\n{_draft_tree()}",
        f"账号：\n{_account_table(db)}",
    ])
    try:
        raw = llm.chat(
            [{"role": "system", "content": DRAFT_SYSTEM}, {"role": "user", "content": user}],
            conf,
            # 用痛点打分那个模型：起草一条管线是一次性的小活，便宜的够用；留空时退回默认模型。
            model_key="pain_model", purpose="draft",
            temperature=0.2,
            timeout=120.0,
        )
        data = llm.parse_json(raw)
    except llm.LLMUnavailable as exc:
        raise HTTPException(502, f"AI 没配出来：{exc}") from exc
    if not isinstance(data, dict):
        raise HTTPException(502, "AI 返回的不是一个对象，再点一次试试")

    graph = _sanitize_graph(data.get("graph"))
    errors = flows.validate(graph)
    # 模型挑的文件夹自己再验一遍：它会编出不存在的路径。
    for n in graph["nodes"]:
        fo = n["config"].get("folder") if n["type"] == "source.folder" else None
        if isinstance(fo, dict) and fo.get("root"):
            try:
                fo["path"] = _check_folder(str(fo["root"]), str(fo.get("path") or ""))
            except HTTPException as exc:
                errors.append({"node": n["id"], "message": f"AI 选的文件夹用不了（{exc.detail}），请自己选一个"})
    if not errors:
        graph = flows.normalize(graph)
    return {
        "name": str(data.get("name") or "").strip()[:60] or "新管线",
        "graph": graph,
        "reason": str(data.get("reason") or "").strip()[:1000],
        "errors": errors,
    }
