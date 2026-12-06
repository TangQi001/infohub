"""需求雷达插件的接口（app/plugins/demand_radar.py）。

采集和生成在 services/demand_radar.py：worker 每分钟看一次，点「生成」时也马上在后台做一份。
模型在设置里选，可以是站点模型或「外部 Agent」。以前宿主机 codex 用的 /claim、/result 接口已经删了。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import OpsRequest
from ..services import demand_radar, runtime_settings

router = APIRouter(prefix="/demand-radar")


class Source(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    url: str = Field(pattern=r"^https://news\.ycombinator\.com/item\?id=[0-9]+$")
    published_at: datetime


class Opportunity(BaseModel):
    title: str = Field(min_length=1, max_length=90)
    audience: str = Field(min_length=1, max_length=120)
    demand: str = Field(min_length=1, max_length=240)
    opportunity: str = Field(min_length=1, max_length=240)
    validation: str = Field(min_length=1, max_length=200)
    sources: list[Source] = Field(min_length=1, max_length=3)


class Report(BaseModel):
    source_count: int = Field(ge=0, le=80)
    items: list[Opportunity] = Field(max_length=5)


class Result(BaseModel):
    started_at: datetime
    report: Report | None = None
    error: str = Field(default="", max_length=300)


@router.get("")
def get_radar(db: Session = Depends(get_db)) -> dict:
    latest = demand_radar.latest(db)
    completed = latest if latest and latest.status == "done" else demand_radar.latest(db, OpsRequest.status == "done")
    return {
        "model": demand_radar.model_spec(runtime_settings.load(db)),
        "status": latest.status if latest else "idle",
        "error": latest.result if latest and latest.status == "failed" else None,
        "generated_at": completed.finished_at if completed else None,
        "report": Report.model_validate_json(completed.result) if completed else None,
    }


@router.post("/generate", status_code=202)
def generate(background_tasks: BackgroundTasks, db: Session = Depends(get_db)) -> dict:
    job = demand_radar.enqueue(db)
    db.commit()
    if job.status == "pending":
        background_tasks.add_task(demand_radar.worker_pass)
    return {"status": job.status}
