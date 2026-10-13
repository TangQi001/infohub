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
