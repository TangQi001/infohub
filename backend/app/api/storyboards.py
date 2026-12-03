"""Only a currently leased task can request a paid InfoHub storyboard."""
import hashlib
import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from ..db import get_db
from ..models import CreateTask, CreateTaskStatus
from ..services import runtime_settings, user_preferences, createhub, desk, llm
from ..services.agents import video, registry

router = APIRouter(prefix="/createhub/tasks")

class StoryboardIn(BaseModel):
    attempt: int
    topic: str = Field(max_length=600)
    source: str = Field(max_length=40000)
    rules: str = Field(max_length=4000)
    template: dict
    images: list[dict[str, str]] = Field(default_factory=list, max_length=100)

@router.post("/{task_id}/storyboard")
def write_storyboard(task_id: int, body: StoryboardIn, db: Session = Depends(get_db)):
    task = db.get(CreateTask, task_id)
    if task is None or task.status is not CreateTaskStatus.running or task.attempts != body.attempt:
        raise HTTPException(409, "任务已不属于这轮出片")
    personal = user_preferences.read(db, task.owner_id)
    conf = {**runtime_settings.load(db), **personal}
    options = createhub.options_for_task(conf, task, member=desk.owned_by_member(db, task))
    spec = (options.get("models") or {}).get("infohub_write") or personal.get("ai_model") or llm.spec_for(conf, "model_createhub_storyboard")
    if not spec:
        raise HTTPException(409, "没有配置 InfoHub 写稿模型")
    raw = json.dumps(body.model_dump(exclude={"attempt"}), ensure_ascii=False, sort_keys=True) + spec
    digest = hashlib.sha256(raw.encode()).hexdigest()
    stored = json.loads(task.options or "{}")
    cached = stored.get("_storyboard_cache") or {}
    if cached.get("digest") == digest:
        return {"storyboard": cached["storyboard"], "cached": True}
    try:
        storyboard = video.write(db, spec=spec, owner_id=task.owner_id, topic=body.topic, source=body.source,
                                 rules=body.rules, template=body.template, images=body.images)
    except registry.ModelUnavailable as exc:
        raise HTTPException(502, str(exc)) from exc
    db.refresh(task)
    if task.status is not CreateTaskStatus.running or task.attempts != body.attempt:
        raise HTTPException(409, "写稿期间任务已换了一轮")
    stored["_storyboard_cache"] = {"digest": digest, "storyboard": storyboard}
    task.options = json.dumps(stored, ensure_ascii=False)
    task.script = "\n".join(b["text"] for b in storyboard["beats"])
    db.commit()
    return {"storyboard": storyboard, "cached": False}
