"""Create GitHub issues from the web UI's quick-issue shortcut.

The token lives in runtime settings (encrypted) and only this module sends it, so
the browser never holds it. Failures are turned into messages the settings page
can act on instead of GitHub's bare status codes.
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from ..config import settings as env

API = "https://api.github.com"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TITLE_MAX = 256
BODY_MAX = 60000


class IssueError(Exception):
    """A problem the user can fix; `status` is the HTTP status the API should answer with."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def http_client() -> httpx.Client:
    return httpx.Client(timeout=20.0, proxy=env.proxy_or_none)


def repo_of(conf: dict[str, Any]) -> str:
    return str(conf.get("github_issue_repo") or "").strip().removeprefix("https://github.com/").strip("/")


def status(conf: dict[str, Any]) -> dict[str, Any]:
    repo = repo_of(conf)
    return {"configured": bool(str(conf.get("github_issue_token") or "").strip() and REPO_RE.match(repo)), "repo": repo}


def create_issue(conf: dict[str, Any], title: str, body: str) -> dict[str, Any]:
    token = str(conf.get("github_issue_token") or "").strip()
    repo = repo_of(conf)
    if not token:
        raise IssueError("还没有填写 GitHub Access Token，请到 设置 → 快捷创建 Issue 里填写", 409)
    if not REPO_RE.match(repo):
        raise IssueError("仓库格式不对，应为 owner/repo", 409)
    title = title.strip()
    if not title:
        raise IssueError("标题不能为空", 422)
    payload: dict[str, Any] = {"title": title[:TITLE_MAX], "body": body[:BODY_MAX]}
    labels = [x.strip() for x in str(conf.get("github_issue_labels") or "").split(",") if x.strip()]
    if labels:
        payload["labels"] = labels[:20]
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "infohub-quick-issue",
    }
    try:
        with http_client() as client:
            res = client.post(f"{API}/repos/{repo}/issues", json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise IssueError(f"连不上 GitHub：{type(exc).__name__}") from exc
    if res.status_code == 201:
        data = res.json()
        return {"number": data["number"], "url": data["html_url"], "title": data["title"]}
    raise IssueError(_explain(res, repo))


def _explain(res: httpx.Response, repo: str) -> str:
    try:
        detail = str(res.json().get("message") or "")
    except ValueError:
        detail = ""
    code = res.status_code
    if code == 401:
        return "Token 无效或已过期，请重新生成后填到设置里"
    if code in (403, 404):
        if code == 403 and "rate limit" in detail.lower():
            return "GitHub 限流了，稍后再试"
        return f"没有权限，或仓库 {repo} 不存在。私有仓库要求 token 选中该仓库并开启 Issues 的读写权限"
    if code == 410:
        return f"仓库 {repo} 关闭了 Issues 功能"
    if code == 422:
        return f"GitHub 拒绝了这条内容：{detail or '参数无效'}"
    return f"GitHub 返回 {code}：{detail or '未知错误'}"
