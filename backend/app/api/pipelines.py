"""视频管线的接口（2026-10-03）：建、改、删、看进度、手动做一条、让 AI 帮着配。

排片本身在 worker（services/pipelines.py 的 pipeline_pass），这里只管增删改查。
任何来自请求的路径都过一遍 _inside，不让 ../ 之类的东西碰到文件系统——
AI 起草时给的路径同样当不可信输入处理：它会编出不存在的文件夹。
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import VideoPipeline
from ..services import llm, pipelines, runtime_settings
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


def _get(db: Session, pipe_id: int) -> VideoPipeline:
    p = db.get(VideoPipeline, pipe_id)
    if p is None:
        raise HTTPException(404, "没有这条管线")
    return p


class PipelineIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    root: str = Field(min_length=1, max_length=20)
    path: str = Field(default="", max_length=1000)
    per_day: int = Field(default=1, ge=1, le=pipelines.PER_DAY_MAX)
    brief: str = Field(default="", max_length=4000)


class PipelinePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    root: str | None = Field(default=None, min_length=1, max_length=20)
    path: str | None = Field(default=None, max_length=1000)
    per_day: int | None = Field(default=None, ge=1, le=pipelines.PER_DAY_MAX)
    brief: str | None = Field(default=None, max_length=4000)
    enabled: bool | None = None


@router.get("")
def list_pipelines(db: Session = Depends(get_db)) -> list[dict]:
    tz = pipelines.report_tz(db)
    rows = db.execute(select(VideoPipeline).order_by(VideoPipeline.id)).scalars()
    return [pipelines.pipeline_out(db, p, tz) for p in rows]


@router.post("", status_code=201)
def create_pipeline(body: PipelineIn, db: Session = Depends(get_db)) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "名字不能是空的")
    rel = _check_folder(body.root, body.path)
    # 新建一律关着：开了就每天花钱出片，得人在列表里看过进度、自己打开。
    p = VideoPipeline(
        name=name, root=body.root, path=rel, per_day=body.per_day, brief=body.brief.strip(), enabled=False
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return pipelines.pipeline_out(db, p)


@router.patch("/{pipe_id}")
def update_pipeline(pipe_id: int, body: PipelinePatch, db: Session = Depends(get_db)) -> dict:
    p = _get(db, pipe_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "名字不能是空的")
        p.name = name
    if body.root is not None or body.path is not None:
        root = body.root if body.root is not None else p.root
        path = body.path if body.path is not None else p.path
        p.path = _check_folder(root, path)
        p.root = root
    if body.per_day is not None:
        p.per_day = body.per_day
    if body.brief is not None:
        p.brief = body.brief.strip()
    if body.enabled is not None:
        p.enabled = body.enabled
    db.commit()
    db.refresh(p)
    return pipelines.pipeline_out(db, p)


@router.delete("/{pipe_id}", status_code=204)
def delete_pipeline(pipe_id: int, db: Session = Depends(get_db)) -> Response:
    """只删管线本身。它排过的视频任务留着：可能正在出片，或者已经做好等着发。"""
    p = _get(db, pipe_id)
    db.delete(p)
    db.commit()
    return Response(status_code=204)


@router.post("/{pipe_id}/run", status_code=201)
def run_one(pipe_id: int, db: Session = Depends(get_db)) -> dict:
    """不管钟点和额度，马上排下一条。记在这条管线名下，所以占今天的额度。"""
    p = _get(db, pipe_id)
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


@router.get("/{pipe_id}/items")
def pipeline_items(pipe_id: int, db: Session = Depends(get_db)) -> dict:
    p = _get(db, pipe_id)
    _d, problem = pipelines.folder_of(p.root, p.path)
    return {"problem": problem, "items": pipelines.items_with_status(db, p)}


# ---------------------------------------------------------------------------
# 让 AI 配一条管线：用户说一句想做什么样的视频线，模型从已有的文件夹里挑一个、写好要求。

DRAFT_TREE_LINES = 300
# 这些目录不给模型看：tuoken 的成片是几十 G 的视频，跟「拿什么当素材」无关，还占行数。
DRAFT_SKIP = {("tuoken", "成片")}

DRAFT_SYSTEM = """你帮用户配置一条「视频管线」：管线指向服务器上的一个文件夹，每天把文件夹里的直接子项一个个做成短视频——
每个子文件夹算一条（里面的文字和图片一起用），每个 .md / .txt 文件算一条。

你会拿到用户的描述、可选的根目录、每个根目录下两层的文件夹（括号里是这个文件夹能做成几条视频）。
从中挑最合适的一个文件夹。只能挑列表里真有的文件夹，不许编造路径；实在没有合适的，path 留空并在 reason 里说明。

只输出一个 JSON 对象，不要任何别的文字：
{"name": "管线名字，10 个字以内", "root": "根目录 id", "path": "根目录下的相对路径，用 / 分隔", "per_day": 每天几条（1-10 的整数，用户没说就 1）, "brief": "交给每条视频的要求：受众、口吻、时长、重点，按用户描述写，200 字以内", "reason": "一两句话说为什么选这个文件夹"}"""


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


@router.post("/draft")
def draft_pipeline(body: DraftIn, db: Session = Depends(get_db)) -> dict:
    """AI 起草一条管线，返回 {name, root, path, per_day, brief, reason, problem}。不落库，用户看过再保存。"""
    conf = runtime_settings.load(db)
    _base_url, api_key, _model = llm.resolve(conf)
    # 只要有密钥就能用：「启用 AI 摘要」管的是阅读器里的摘要按钮，痛点打分也不看它（pain.py）。
    if not api_key:
        raise HTTPException(409, "没配 AI 密钥（设置 → 内容处理 → AI 通路）；也可以不用 AI，直接在下面填表")

    user = f"用户的描述：\n{body.description.strip()}\n\n可选的根目录和文件夹：\n{_draft_tree()}"
    try:
        raw = llm.chat(
            [{"role": "system", "content": DRAFT_SYSTEM}, {"role": "user", "content": user}],
            conf,
            # 用痛点打分那个模型：起草一条管线是一次性的小活，便宜的够用；而且它是一直在跑、确认能通的那个。
            # 默认模型（ai_model）2026-10-03 还是 gpt-4o-mini，nai 网关上没有渠道。打分模型留空时 resolve 会退回默认模型。
            model_key="pain_model",
            temperature=0.2,
            timeout=90.0,
        )
        data = llm.parse_json(raw)
    except llm.LLMUnavailable as exc:
        raise HTTPException(502, f"AI 没配出来：{exc}") from exc
    if not isinstance(data, dict):
        raise HTTPException(502, "AI 返回的不是一个对象，再点一次试试")

    try:
        per_day = int(data.get("per_day") or 1)
    except (TypeError, ValueError):
        per_day = 1
    out = {
        "name": str(data.get("name") or "").strip()[:60],
        "root": str(data.get("root") or "").strip(),
        "path": _norm_path(str(data.get("path") or "")),
        "per_day": min(max(per_day, 1), pipelines.PER_DAY_MAX),
        "brief": str(data.get("brief") or "").strip()[:4000],
        "reason": str(data.get("reason") or "").strip()[:1000],
        "problem": None,
    }
    # 模型挑的文件夹自己再验一遍；不对就把路径清掉、说清楚，让人在表单里自己点。
    if out["root"] not in FILE_ROOTS:
        out["problem"] = f"AI 选的根目录「{out['root']}」不存在，请自己选一个"
        out["root"] = ""
        out["path"] = ""
    elif not out["path"]:
        out["problem"] = "AI 没挑出具体文件夹，请在下面自己点选"
    else:
        try:
            out["path"] = _check_folder(out["root"], out["path"])
        except HTTPException as exc:
            out["problem"] = f"AI 选的文件夹「{out['path']}」用不了（{exc.detail}），请在下面自己点选"
            out["path"] = ""
    return out
