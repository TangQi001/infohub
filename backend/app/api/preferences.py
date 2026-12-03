"""Personal settings, separate from administrator configuration."""
import json
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from ..db import get_db
from ..config import settings
from ..services import user_preferences
from .auth import principal_of

router = APIRouter(prefix="/preferences")

@router.get("")
def get_preferences(request: Request, db: Session = Depends(get_db)):
    uid = principal_of(request).user_id
    templates = []
    try:
        snapshot = json.loads((Path(settings.data_dir) / "createhub/_status/beatreel.json").read_text())
        templates = [{k: t.get(k) for k in ("id", "name")} for t in snapshot.get("templates", [])]
    except (OSError, ValueError):
        pass
    return {"values": user_preferences.read(db, uid), "models": user_preferences.models(db),
            "templates": templates}

@router.put("")
def put_preferences(body: dict, request: Request, db: Session = Depends(get_db)):
    try:
        result = user_preferences.save(db, principal_of(request).user_id, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return result


@router.patch("")
def patch_preferences(body: dict, request: Request, db: Session = Depends(get_db)):
    try:
        result = user_preferences.save(db, principal_of(request).user_id, body, partial=True)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return result
