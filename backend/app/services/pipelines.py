"""视频管线（2026-10-03）：指向自己的一个素材文件夹，按天把里面的东西一个个做成视频。

一条管线 = 一个文件夹 + 每天几条 + 一段要求。文件夹的**直接子项**就是一条条视频：
子文件夹一条（里面的文字和图一起交给 beatreel）、.md / .markdown / .txt 一条，按名字排；
点开头的、FILE_SKIP 里的、别的文件类型都不算。

做没做过不另建表记：子项的 slug 就是工作台「文件」页手动排时用的那个
（createhub.slug_for_file），create_tasks 里有这一行——不管排着、做完还是失败——就算做过。
好处是手动排过的不会被管线再排一遍；失败的也不自动重来，和教程片一样要人看过再重试
（在「文件」页或队列里手动再点一次，enqueue_file 会原地复活它）。

两条管线指着同一个文件夹时子项也是同一批 slug，谁先排算谁的，不会重复出片。

排片节奏照抄 tutorial_pass：到日报的钟点之后，把「今天由这条管线排的」补到每天几条。
额度按 origin = pipe:<id> 数，人在页面上点「现在做一条」也记在这条管线名下、占当天额度——
否则手动点完一条，五分钟后的轮询又按满额补，一天就多出一条。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import CreateTask, VideoPipeline
from . import createhub, reports, runtime_settings
from .file_roots import FILE_ROOTS, FILE_SKIP

logger = logging.getLogger(__name__)

# 单个文件能当一条视频的类型：只收文字。图片、视频单独一个不够撑一条片子，放进子文件夹再说。
ITEM_EXTS = {".md", ".markdown", ".txt"}

PER_DAY_MAX = 10


def origin_of(p: VideoPipeline) -> str:
    return f"pipe:{p.id}"


def folder_of(root: str, path: str) -> tuple[Path | None, str | None]:
    """(管线文件夹的绝对路径, 问题)。二者恰有一个是 None。

    路径在建管线时已经校验过，这里再挡一遍：数据库里的值可能被手改过，
    而 worker 不该因为一行坏数据去读根目录外面的东西。
    """
    item = FILE_ROOTS.get(root)
    if item is None:
        return None, f"没有这个根目录：{root}"
    label, base, _desc = item
    if not base.is_dir():
        return None, f"「{label}」没有挂进来（服务器 .env 里没配这个目录）"
    parts = [x for x in (path or "").split("/") if x]
    if any(x.startswith(".") for x in parts):
        return None, f"路径不合法：{path}"
    base_r = base.resolve()
    d = base_r.joinpath(*parts).resolve() if parts else base_r
    if d != base_r and base_r not in d.parents:
        return None, f"路径不合法：{path}"
    if not d.is_dir():
        return None, f"文件夹不在了：{label}/{path}"
    return d, None


def items_in(d: Path, rel: str) -> list[dict]:
    out: list[dict] = []
    try:
        children = list(d.iterdir())
    except OSError as exc:
        logger.warning("管线文件夹读不了（%s）：%s", d, exc)
        return []
    for child in children:
        name = child.name
        if name.startswith(".") or name in FILE_SKIP:
            continue
        try:
            is_dir = child.is_dir()
        except OSError:
            continue
        if is_dir:
            title = name
        elif child.suffix.lower() in ITEM_EXTS:
            title = child.stem
        else:
            continue
        out.append({
            "name": name,
            "path": f"{rel}/{name}" if rel else name,
            "type": "dir" if is_dir else "file",
            "title": title,
        })
    out.sort(key=lambda i: i["name"].lower())
    return out


def list_items(p: VideoPipeline) -> list[dict]:
    """管线的全部子项，按名字排：[{name, path, type, title}]。文件夹不在就是空的。"""
    d, _problem = folder_of(p.root, p.path)
    if d is None:
        return []
    return items_in(d, p.path)


def _slug(p: VideoPipeline, item: dict) -> str:
    return createhub.slug_for_file(p.root, item["path"])


def _tasks_for(db: Session, p: VideoPipeline, items: list[dict]) -> dict[str, CreateTask]:
    slugs = [_slug(p, i) for i in items]
    if not slugs:
        return {}
    return {
        t.slug: t for t in db.execute(select(CreateTask).where(CreateTask.slug.in_(slugs))).scalars()
    }


def _midnight_utc(tz) -> datetime:
    now_local = datetime.now(tz)
    return now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _today_count(db: Session, p: VideoPipeline, midnight: datetime) -> int:
    return db.scalar(
        select(func.count(CreateTask.id)).where(
            CreateTask.origin == origin_of(p),
            CreateTask.requested_at >= midnight,
        )
    ) or 0


def report_tz(db: Session):
    conf = runtime_settings.load(db)
    return reports.get_tz(str(conf.get("report_timezone") or ""))


def progress(db: Session, p: VideoPipeline, tz=None) -> dict:
    """{total, done, today, next}：一共几条、做过几条、今天排了几条、接下来三条的名字。"""
    tz = tz or report_tz(db)
    items = list_items(p)
    tasks = _tasks_for(db, p, items)
    left = [i["name"] for i in items if _slug(p, i) not in tasks]
    return {
        "total": len(items),
        "done": len(items) - len(left),
        "today": _today_count(db, p, _midnight_utc(tz)),
        "next": left[:3],
    }


def pending_items(db: Session, p: VideoPipeline, limit: int | None = None) -> list[dict]:
    """还没做过的子项，按顺序，最多 limit 条。"""
    items = list_items(p)
    tasks = _tasks_for(db, p, items)
    left = [i for i in items if _slug(p, i) not in tasks]
    return left if limit is None else left[:limit]


def items_with_status(db: Session, p: VideoPipeline) -> list[dict]:
    """全部子项，每项带 done 和对应任务（id、状态、来源）。"""
    items = list_items(p)
    tasks = _tasks_for(db, p, items)
    out = []
    for i in items:
        t = tasks.get(_slug(p, i))
        out.append({
            **i,
            "done": t is not None,
            "task": {"id": t.id, "status": t.status.value, "origin": t.origin} if t else None,
        })
    return out


def enqueue_item(db: Session, p: VideoPipeline, item: dict) -> tuple[CreateTask, bool]:
    return createhub.enqueue_file(
        db,
        p.root,
        item["path"],
        title=item["title"],
        brief=p.brief or "",
        origin=origin_of(p),
        source=f"管线 · {p.name}"[:200],
    )


def pipeline_out(db: Session, p: VideoPipeline, tz=None) -> dict:
    _d, problem = folder_of(p.root, p.path)
    root_meta = FILE_ROOTS.get(p.root)
    return {
        "id": p.id,
        "name": p.name,
        "root": p.root,
        "root_label": root_meta[0] if root_meta else p.root,
        "path": p.path,
        "per_day": p.per_day,
        "brief": p.brief or "",
        "enabled": bool(p.enabled),
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        # 文件夹不在 / 根目录没挂进来时的一句话；正常是 None。
        "problem": problem,
        "progress": progress(db, p, tz),
    }


def list_pipelines(db: Session) -> list[dict]:
    """给系统总览画流程图用：每条**老**管线（还没有图）一行，带进度。时区只取一次。

    有图的管线由 services/flows.py 的 system_lanes 按节点画。
    """
    tz = report_tz(db)
    out = []
    for p in db.execute(
        select(VideoPipeline).where(VideoPipeline.graph.is_(None)).order_by(VideoPipeline.id)
    ).scalars():
        _d, problem = folder_of(p.root, p.path)
        root_meta = FILE_ROOTS.get(p.root)
        out.append({
            "id": p.id,
            "name": p.name,
            "root": p.root,
            "root_label": root_meta[0] if root_meta else p.root,
            "path": p.path,
            "enabled": bool(p.enabled),
            "per_day": p.per_day,
            "problem": problem,
            "progress": progress(db, p, tz),
        })
    return out


def pipeline_pass(db: Session, conf: dict, tz) -> list[tuple[VideoPipeline, list[CreateTask]]]:
    """到日报的钟点之后，把每条开着的管线今天的片子补够「每天几条」。返回 [(管线, 新排的任务)]。

    一条管线出问题（文件夹被挪走、根目录没挂）只跳过它自己，记一条警告，别的照排。
    额度先算：今天已经排满的管线连文件夹都不去读，免得每五分钟为一个挪走的文件夹报一次警告。
    """
    now_local = datetime.now(tz)
    if now_local.hour < int(conf.get("report_hour") or 8):
        return []
    midnight = _midnight_utc(tz)

    results: list[tuple[VideoPipeline, list[CreateTask]]] = []
    # 只排还没有图的老管线：有图的由 services/flows.py 按节点跑（定时触发在 worker 的 flows_pass）。
    pipes = list(
        db.execute(
            select(VideoPipeline)
            .where(VideoPipeline.enabled.is_(True), VideoPipeline.graph.is_(None))
            .order_by(VideoPipeline.id)
        ).scalars()
    )
    for p in pipes:
        try:
            # 每条管线一个保存点：一条的数据库错误不连累前面已经排好的。
            with db.begin_nested():
                per_day = min(max(int(p.per_day or 1), 1), PER_DAY_MAX)
                room = per_day - _today_count(db, p, midnight)
                if room <= 0:
                    continue
                _d, problem = folder_of(p.root, p.path)
                if problem:
                    logger.warning("管线 %s「%s」跳过：%s", p.id, p.name, problem)
                    continue
                picked: list[CreateTask] = []
                for item in pending_items(db, p, room):
                    task, created = enqueue_item(db, p, item)
                    if created:
                        picked.append(task)
                if picked:
                    results.append((p, picked))
        except Exception:
            logger.exception("管线 %s「%s」这一轮排片出错，跳过", p.id, p.name)
    return results
