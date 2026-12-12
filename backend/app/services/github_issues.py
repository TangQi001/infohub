"""Create GitHub issues from the web UI's quick-issue shortcut.

The token lives in runtime settings (encrypted) and only this module sends it, so
the browser never holds it. Failures are turned into messages the settings page
can act on instead of GitHub's bare status codes.
"""
from __future__ import annotations

import base64
import binascii
import logging
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from ..config import settings as env

logger = logging.getLogger(__name__)

API = "https://api.github.com"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TITLE_MAX = 256
BODY_MAX = 60000
# 截图随 Issue 一起存进仓库的这个分支（不是 master，不会触发 CI / 发版），正文里用图片链接引用。
ASSET_BRANCH = "issue-assets"
SCREENSHOT_MAX_BYTES = 6 * 1024 * 1024
_DATA_URL = re.compile(r"^data:image/(jpeg|png);base64,", re.I)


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


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "infohub-quick-issue",
    }


def decode_screenshot(data_url: str) -> tuple[bytes, str]:
    """data URL → (字节, 扩展名)。只认 jpeg / png，超限或不是图片都按 422 拒绝。"""
    match = _DATA_URL.match(data_url or "")
    if not match:
        raise IssueError("截图格式不对，只支持 jpeg / png", 422)
    try:
        raw = base64.b64decode(data_url[match.end():], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise IssueError("截图数据损坏", 422) from exc
    if not raw or len(raw) > SCREENSHOT_MAX_BYTES:
        raise IssueError("截图为空或超过 6 MB", 422)
    kind = match.group(1).lower()
    magic_ok = raw.startswith(b"\xff\xd8\xff") if kind == "jpeg" else raw.startswith(b"\x89PNG\r\n\x1a\n")
    if not magic_ok:
        raise IssueError("截图内容不是有效的图片", 422)
    return raw, "jpg" if kind == "jpeg" else "png"


def upload_screenshot(client: httpx.Client, token: str, repo: str, data_url: str) -> str:
    """把截图提交到仓库的 issue-assets 分支，返回可放进 Markdown 的图片地址。"""
    raw, ext = decode_screenshot(data_url)
    headers = _headers(token)
    ref = client.get(f"{API}/repos/{repo}/git/ref/heads/{ASSET_BRANCH}", headers=headers)
    if ref.status_code == 404:
        info = client.get(f"{API}/repos/{repo}", headers=headers)
        if info.status_code != 200:
            raise IssueError(_explain(info, repo))
        base = client.get(f"{API}/repos/{repo}/git/ref/heads/{info.json().get('default_branch') or 'master'}", headers=headers)
        if base.status_code != 200:
            raise IssueError(_explain(base, repo))
        made = client.post(f"{API}/repos/{repo}/git/refs", headers=headers,
                           json={"ref": f"refs/heads/{ASSET_BRANCH}", "sha": base.json()["object"]["sha"]})
        if made.status_code not in (201, 422):  # 422 = 别处刚好建好了
            raise IssueError(_explain(made, repo))
    elif ref.status_code != 200:
        raise IssueError(_explain(ref, repo))
    path = f"screenshots/{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(4)}.{ext}"
    put = client.put(f"{API}/repos/{repo}/contents/{path}", headers=headers,
                     json={"message": "issue 截图", "content": base64.b64encode(raw).decode(), "branch": ASSET_BRANCH})
    if put.status_code not in (200, 201):
        raise IssueError(_explain(put, repo))
    return f"https://github.com/{repo}/raw/{ASSET_BRANCH}/{path}"


def validate(conf: dict[str, Any], title: str, screenshot: str | None) -> str:
    """发之前能当场查出来的问题（没填 token、仓库不对、标题空、截图格式不对）。返回整理过的标题。"""
    token = str(conf.get("github_issue_token") or "").strip()
    repo = repo_of(conf)
    if not token:
        raise IssueError("还没有填写 GitHub Access Token，请到 设置 → 快捷创建 Issue 里填写", 409)
    if not REPO_RE.match(repo):
        raise IssueError("仓库格式不对，应为 owner/repo", 409)
    title = title.strip()
    if not title:
        raise IssueError("标题不能为空", 422)
    if screenshot:
        decode_screenshot(screenshot)  # 先校验：格式不对直接报错，不创建半截 Issue
    return title


def create_issue(conf: dict[str, Any], title: str, body: str, screenshot: str | None = None) -> dict[str, Any]:
    token = str(conf.get("github_issue_token") or "").strip()
    repo = repo_of(conf)
    title = validate(conf, title, screenshot)
    payload: dict[str, Any] = {"title": title[:TITLE_MAX], "body": body[:BODY_MAX]}
    labels = [x.strip() for x in str(conf.get("github_issue_labels") or "").split(",") if x.strip()]
    if labels:
        payload["labels"] = labels[:20]
    headers = _headers(token)
    shot_error: str | None = None
    try:
        with http_client() as client:
            if screenshot:
                # 截图传不上去（token 没有仓库内容写权限等）不该让整条反馈丢掉：照样建 Issue，正文里说明。
                try:
                    image = upload_screenshot(client, token, repo, screenshot)
                    payload["body"] = f"{body[:BODY_MAX - 400]}\n\n![页面截图]({image})"
                except IssueError as exc:
                    shot_error = str(exc)
                    payload["body"] = f"{body[:BODY_MAX - 400]}\n\n> 截图没能上传：{shot_error}"
            res = client.post(f"{API}/repos/{repo}/issues", json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise IssueError(f"连不上 GitHub：{type(exc).__name__}") from exc
    if res.status_code == 201:
        data = res.json()
        out = {"number": data["number"], "url": data["html_url"], "title": data["title"]}
        if shot_error:
            out["screenshot_error"] = shot_error
        return out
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


# ---------------------------------------------------------------------------------------------
# 后台创建（2026-12-12，issue #6）：点「发布」后页面立刻收起来，上传截图、建 Issue 在后台做。
# 任务只存在 api 进程的内存里（api 是单进程），重启就没了；前端轮询到结果后弹提示，失败了可以重试。
_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()
_JOB_KEEP = 50
_JOB_TTL = 3600


def _prune(now: float) -> None:
    for jid in [j for j, v in _jobs.items() if v["status"] != "running" and now - v["at"] > _JOB_TTL]:
        del _jobs[jid]
    while len(_jobs) > _JOB_KEEP:
        del _jobs[next(iter(_jobs))]


def _run(jid: str, conf: dict[str, Any], title: str, body: str, screenshot: str | None) -> None:
    try:
        result = create_issue(conf, title, body, screenshot)
        outcome = {"status": "done", "result": result}
    except IssueError as exc:
        outcome = {"status": "failed", "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - 后台线程里的意外也要变成一条能看的失败
        logger.exception("background issue creation crashed")
        outcome = {"status": "failed", "error": f"创建失败：{type(exc).__name__}"}
    with _jobs_lock:
        _jobs[jid].update(outcome, at=time.time())


def submit(conf: dict[str, Any], title: str, body: str, screenshot: str | None = None) -> dict[str, Any]:
    """校验通过就排进后台，立刻返回任务；校验不过（没配 token、标题空……）当场抛 IssueError。"""
    title = validate(conf, title, screenshot)
    jid = secrets.token_hex(8)
    with _jobs_lock:
        _prune(time.time())
        _jobs[jid] = {"id": jid, "status": "running", "title": title, "at": time.time()}
    threading.Thread(target=_run, args=(jid, dict(conf), title, body, screenshot), daemon=True,
                     name=f"issue-{jid}").start()
    return job(jid) or {"id": jid, "status": "running"}


def job(jid: str) -> dict[str, Any] | None:
    with _jobs_lock:
        row = _jobs.get(jid)
        return None if row is None else {k: v for k, v in row.items() if k != "at"}
