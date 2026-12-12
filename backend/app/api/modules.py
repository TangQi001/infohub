"""Module registry and live health checks."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from ..db import get_db
from ..modules import STAGES, all_modules
from ..services import heartbeat, runtime_settings
from ..services.module_health import STALE, _status
router = APIRouter(prefix="/modules")
@router.get("")

def list_modules(db: Session = Depends(get_db)) -> dict:
    conf = runtime_settings.load(db)
    out = []
    for m in all_modules():
        try:
            m["state"], m["status"] = _status(db, m["id"], conf)
        except Exception as exc:  # noqa: BLE001 - 一个模块查不出来不该拖垮整页
            m["state"], m["status"] = "warn", f"状态查不出来：{exc}"
        out.append(m)
    procs = {n: heartbeat.read(n) for n in STALE}
    return {"stages": [{"id": k, "label": v} for k, v in STAGES.items()], "modules": out, "processes": procs}


@router.get("/collect")
def collect_modules(db: Session = Depends(get_db)) -> dict:
    """每个采集模块一行：抓取间隔（设置项里的当前值）、它有几个源、上次抓取、报错的有几个。

    登记表在 collectors/schedule.py；设置中心「抓取与提取 → 抓取频率」按这个渲染，新模块登记后自己长出一行。
    """
    from sqlalchemy import case, func, select

    from ..collectors.schedule import COLLECT_MODULES
    from ..models import Feed, FeedKind

    conf = runtime_settings.load(db)
    stats: dict[str, dict] = {}
    for kind, total, active, last, failing in db.execute(
        select(
            Feed.kind, func.count(Feed.id),
            func.sum(case((Feed.is_active.is_(True), 1), else_=0)),
            func.max(Feed.last_fetched_at),
            func.sum(case((Feed.last_error.is_not(None), 1), else_=0)),
        ).group_by(Feed.kind)
    ):
        key = kind.value if isinstance(kind, FeedKind) else str(kind)
        stats[key] = {"feeds": int(total or 0), "active": int(active or 0), "last_fetched_at": last,
                      "failing": int(failing or 0)}
    out = []
    for m in COLLECT_MODULES:
        st = stats.get(m.kind) or {"feeds": 0, "active": 0, "last_fetched_at": None, "failing": 0}
        out.append({
            "id": m.job, "kind": m.kind, "label": m.label, "key": m.key, "default": m.default,
            "interval": int(conf.get(m.key) or m.default), "runs_in": m.runs_in, "help": m.help,
            **st,
        })
    return {"modules": out}
