"""Quick GitHub issue creation (web shortcut). Admin-only: not in MEMBER_ROUTES."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services import github_issues, runtime_settings

router = APIRouter(prefix="/github-issues", tags=["github"])


class IssueIn(BaseModel):
    title: str = Field(max_length=github_issues.TITLE_MAX * 2)
    body: str = Field(default="", max_length=github_issues.BODY_MAX * 2)


@router.get("/status")
def issue_status(db: Session = Depends(get_db)) -> dict:
    return github_issues.status(runtime_settings.load(db, fresh=True))


@router.post("", status_code=201)
def create_issue(body: IssueIn, db: Session = Depends(get_db)) -> dict:
    try:
        return github_issues.create_issue(runtime_settings.load(db, fresh=True), body.title, body.body)
    except github_issues.IssueError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
