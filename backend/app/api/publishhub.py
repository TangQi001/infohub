"""Native PublishHub APIs use the platform's existing authentication boundary."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from datetime import date
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..db import get_db
from ..models import Entry, Feed, FeedKind
from ..services import publishhub_client, publishhub_reports, tenancy

router = APIRouter(prefix='/publishhub', tags=['publishhub'])


@router.get('/reports')
def report_entries(request: Request, db: Session = Depends(get_db)):
    feed = db.scalar(select(Feed).where(Feed.kind == FeedKind.push, Feed.external_id == publishhub_reports.SOURCE))
    entries = [] if feed is None else db.scalars(select(Entry).where(Entry.feed_id == feed.id).order_by(Entry.published_at.desc()).limit(60)).all()
    states = tenancy.states_for(db, tenancy.uid_of(request, db), [e.id for e in entries])
    return {'feed_id': feed.id if feed else None, 'folder': feed.folder if feed else publishhub_reports.FOLDER,
            'schedule': '每天 08:00（北京时间），生成前一天的报告',
            'reports': [{'id': e.id, 'title': e.title, 'published_at': e.published_at.isoformat(), 'is_read': bool(getattr(states.get(e.id), 'is_read', False))} for e in entries]}


class DailyReportIn(BaseModel):
    day: date | None = None


@router.post('/reports/generate')
def generate_report(body: DailyReportIn, db: Session = Depends(get_db)):
    try:
        entry, created = publishhub_reports.generate(db, body.day)
        db.commit()
        return {'entry_id': entry.id, 'feed_id': entry.feed_id, 'created': created}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (httpx.HTTPError, KeyError) as exc:
        db.rollback()
        raise HTTPException(502, '发布数据读取失败，请稍后重试') from exc


_ALLOWED = {
    'GET': (r'platforms', r'accounts', r'accounts/browser-login/[0-9a-f]{32}', r'jobs', r'jobs/\d+', r'metrics/capabilities', r'metrics/overview', r'metrics/works', r'metrics/work/\d+/trend'),
    'POST': (r'upload', r'jobs', r'accounts', r'accounts/login-hint', r'accounts/browser-login', r'accounts/browser-login/[0-9a-f]{32}/(?:input|cancel)', r'metrics/sync', r'targets/\d+/retry', r'targets/\d+/reset'),
    'DELETE': (r'accounts/\d+', r'jobs/\d+'),
}

_ALLOWED['GET'] += (
    r'workbuddy/(?:workflow|workflow/jobs/[a-f0-9-]{36}|days/\d{4}-\d{2}-\d{2}|settings|publish/plan/\d{4}-\d{2}-\d{2})',
    r'workbuddy/auth/browser-login/[a-f0-9]{32}',
)
_ALLOWED['POST'] += (
    r'workbuddy/(?:workflow/run|workflow/reviews|auth/check|auth/reload|settings|publish)',
    r'workbuddy/auth/browser-login(?:/[a-f0-9]{32}/(?:input|cancel))?',
)


async def _read_body(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise HTTPException(413, '请求过大')
    return bytes(body)


async def _scoped_publish_job(request: Request) -> bytes:
    body = await _read_body(request, 256 * 1024)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(422, '发布任务应该使用 JSON') from exc
    if not isinstance(data, dict) or not isinstance(data.get('media_paths', []), list):
        raise HTTPException(422, 'media_paths 应该是数组')
    root = os.environ.get('INFOHUB_PUBLISHHUB_MEDIA_DIR', '/shared-media').rstrip('/')
    uploaded = re.compile(re.escape(root) + r'/[a-f0-9]{32}\.[a-z0-9]{1,7}')
    if any(not isinstance(path, str) or not uploaded.fullmatch(path) for path in data.get('media_paths', [])):
        raise HTTPException(422, '请使用 PublishHub 上传接口返回的媒体路径')
    return body


@router.api_route('/{path:path}', methods=['GET', 'POST', 'DELETE'])
async def publish_api(path: str, request: Request):
    if not any(re.fullmatch(pattern, path) for pattern in _ALLOWED.get(request.method, ())):
        raise HTTPException(404, '发布接口不存在')
    headers = {key: request.headers[key] for key in ('content-type', 'content-length') if key in request.headers}
    target = f'{publishhub_client.base_url()}/api/{path}'
    content = request.stream() if request.method == 'POST' else None
    if path == 'jobs' and request.method == 'POST' and getattr(request.state, 'integration_scopes', None) is not None:
        content = await _scoped_publish_job(request)
    if path.startswith('workbuddy/'):
        try:
            headers['x-wbc-token'] = Path('/data/workbuddy-bridge-token').read_text().strip()
        except OSError as exc:
            raise HTTPException(503, 'WorkBuddy 工作流尚未连接') from exc
        host = urlsplit(publishhub_client.base_url()).hostname
        target = f'http://{host}:8787/api/{path.removeprefix("workbuddy/")}'
        if request.method == 'POST':
            content = await _read_body(request, 128 * 1024)
    response_headers = {'Cache-Control': 'no-store'} if path.startswith('workbuddy/auth/') else None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=10), trust_env=False) as client:
            # Preserve streaming uploads instead of buffering a whole video in API memory.
            upstream = await client.request(request.method, target,
                                            params=request.query_params, headers=headers,
                                            content=content)
        if path.startswith('workbuddy/') and upstream.status_code >= 400:
            try:
                detail = upstream.json().get('error') or 'WorkBuddy 请求失败'
            except ValueError:
                detail = 'WorkBuddy 服务暂不可用'
            raise HTTPException(upstream.status_code, detail, headers=response_headers)
        return Response(content=upstream.content, status_code=upstream.status_code,
                        media_type=upstream.headers.get('content-type', 'application/json'),
                        headers=response_headers)
    except httpx.HTTPError as exc:
        raise HTTPException(502, '发布引擎暂时无法连接，请稍后重试') from exc
