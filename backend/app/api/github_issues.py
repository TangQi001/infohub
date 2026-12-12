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
    # 页面截图（data:image/jpeg;base64,…），可选；会存进仓库的 issue-assets 分支并在正文里引用。
    screenshot: str | None = Field(default=None, max_length=github_issues.SCREENSHOT_MAX_BYTES * 2)


@router.get("/status")
def issue_status(db: Session = Depends(get_db)) -> dict:
    return github_issues.status(runtime_settings.load(db, fresh=True))


@router.post("", status_code=201)
def create_issue(body: IssueIn, db: Session = Depends(get_db)) -> dict:
    try:
        return github_issues.create_issue(runtime_settings.load(db, fresh=True), body.title, body.body, body.screenshot)
    except github_issues.IssueError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
