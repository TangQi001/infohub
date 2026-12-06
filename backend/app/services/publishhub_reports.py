"""Publishing reports are ordinary InfoHub entries, grouped with other reading."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from html import escape, unescape
from zoneinfo import ZoneInfo
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from ..models import Entry, Feed, FeedKind, Folder
from . import tenancy
from . import publishhub_client

TZ = ZoneInfo('Asia/Shanghai')
SOURCE = 'publishhub:daily'
FOLDER = '运营日报'
NAMES = {'douyin':'抖音','xhs':'小红书','kuaishou':'快手','shipinhao':'视频号','bilibili':'B站','weibo':'微博','hupu':'虎扑','baijiahao':'百家号','youtube':'YouTube','zhihu':'知乎'}


def yesterday() -> date:
    return datetime.now(TZ).date() - timedelta(days=1)


def _lock(db):
    if db.get_bind().dialect.name == 'postgresql':
        db.execute(select(func.pg_advisory_xact_lock(81008321)))


def ensure_source(db: Session) -> Feed:
    _lock(db)
    feed = db.scalar(select(Feed).where(Feed.kind == FeedKind.push, Feed.external_id == SOURCE))
    if feed:
        # 多用户：内部源挂在主管理员名下，阅读器里才看得到（老库迁移时已经挂过，这里兜底）。
        tenancy.ensure_admin_subscription(db, feed, FOLDER)
        return feed
    admin = tenancy.primary_admin_id(db)
    if not db.scalar(select(Folder).where(Folder.name == FOLDER, Folder.owner_id == admin)):
        db.add(Folder(owner_id=admin, name=FOLDER, icon='📊', sort_order=0))
        db.flush()
    feed = Feed(kind=FeedKind.push, external_id=SOURCE, title='PublishHub · 每日运营报告', folder=FOLDER,
                is_active=True, pain_scan=False, site_url=None)
    db.add(feed)
    db.flush()
    tenancy.ensure_admin_subscription(db, feed, FOLDER)
    return feed


def render_report(payload: dict) -> tuple[str, str]:
    day = escape(payload['day'])
    summary = payload['summary']
    published = int(summary.get('published', 0))
    failed = int(summary.get('failed', 0))
    needs_review = int(summary.get('needs_review', 0))
    outcomes = [('确认上线', published), ('出现失败', failed), ('需人工核对', needs_review)]
    activity = [('新建任务', 'new_jobs'), ('新增发布目标', 'new_targets'), ('提交到平台', 'submitted')]
    cards = ''.join(
        f'<div><dt>{label}</dt><dd>{value:,}</dd></div>' for label, value in outcomes
    )
    activity_cards = ''.join(
        f'<div><dt>{label}</dt><dd>{int(summary.get(key, 0)):,}</dd></div>' for label, key in activity
    )
    html = (
        '<section data-report-panel><h2>发布概览</h2>'
        f'<p data-report-meta><time datetime="{day}">{day}</time> · 北京时间全天</p>'
        f'<dl data-report-metrics>{cards}</dl>'
    )
    if failed or needs_review:
        html += '<p data-report-alert>有失败或待核对记录，可在 PublishHub 的发布记录里处理。</p>'
    html += f'<dl data-report-metrics>{activity_cards}</dl></section>'
    html += '<section data-report-panel><h2>平台表现</h2>'
    rows = payload.get('platforms', [])
    if rows:
        html += '<table><thead><tr><th>平台</th><th>新增目标</th><th>提交</th><th>上线</th><th>失败</th><th>需核对</th></tr></thead><tbody>'
        for row in rows:
            html += '<tr><th scope="row">'+escape(NAMES.get(row['platform'], row['platform']))+'</th>'+''.join(f'<td>{int(row.get(key,0)):,}</td>' for key in ['new_targets','submitted','published','failed','needs_review'])+'</tr>'
        html += '</tbody></table>'
    else:
        html += '<p>当日没有发布任务或状态变更。</p>'
    html += '</section><section data-report-panel><h2>账号快照</h2>'
    accounts = payload.get('accounts', [])
    if accounts:
        html += '<table><thead><tr><th>账号</th><th>平台</th><th>粉丝</th><th>粉丝变化</th><th>作品数</th></tr></thead><tbody>'
        for row in accounts:
            delta = row.get('fans_delta')
            change = '缺少基线' if delta is None else f'{delta:+,}'
            html += f'<tr><td>{escape(row["label"])}</td><td>{escape(NAMES.get(row["platform"],row["platform"]))}</td><td>{row["followers"]:,}</td><td>{change}</td><td>{row["works_count"]:,}</td></tr>'
        html += '</tbody></table>'
    else:
        html += '<p>当日没有可用账号快照，粉丝及作品数暂缺。</p>'
    metrics = payload.get('work_metrics', {})
    html += '</section><section data-report-panel><h2>作品互动</h2>'
    if metrics.get('sampled_works', 0):
        html += f'<p>当日采集 {metrics["sampled_works"]} 个作品，其中 {metrics.get("comparable_works",0)} 个有历史基线。</p><table><thead><tr><th>指标</th><th>快照合计</th><th>可比作品增量</th><th>可比作品数</th></tr></thead><tbody>'
        for key,label in [('views','播放'),('likes','点赞'),('comments','评论'),('collects','收藏'),('shares','分享')]:
            val,delta = metrics.get('totals',{}).get(key),metrics.get('changes',{}).get(key)
            html += f'<tr><td>{label}</td><td>{"暂缺" if val is None else format(val,",")}</td><td>{"缺少基线" if delta is None else format(delta,"+,")}</td><td>{metrics.get("baseline_coverage",{}).get(key,0)}</td></tr>'
        html += '</tbody></table>'
    else:
        html += '<p>当日没有作品指标快照；播放、点赞、评论、收藏、分享暂缺。</p>'
    html += '</section>'
    if notes := payload.get('notes'):
        html += '<details><summary>统计说明</summary><ul>'+''.join('<li>'+escape(note)+'</li>' for note in notes)+'</ul></details>'
    html += '<p><a href="/?workspace=publishhub&amp;section=jobs">打开 PublishHub 发布记录</a></p>'
    text = unescape(' '.join(re.sub('<[^>]+>', ' ', html).split()))
    return html, text


def generate(db: Session, day: date | None = None) -> tuple[Entry, bool]:
    day = day or yesterday()
    if day >= datetime.now(TZ).date():
        raise ValueError('只能生成已结束日期的运营日报')
    feed = ensure_source(db)
    external_id = f'publishhub-daily:{day.isoformat()}'
    entry = db.scalar(select(Entry).where(Entry.feed_id == feed.id, Entry.external_id == external_id))
    if entry:
        return entry, False
    payload = publishhub_client.daily_facts(day.isoformat())
    html, text = render_report(payload)
    now = datetime.now(timezone.utc)
    entry = Entry(feed_id=feed.id, external_id=external_id, title=f'PublishHub 每日运营报告 · {day.isoformat()}',
                  author='PublishHub', content_html=html, content_text=text, summary=None,
                  published_at=datetime.combine(day + timedelta(days=1), time.min, TZ), translated_at=now)
    db.add(entry)
    feed.last_fetched_at = now
    feed.last_error = None
    db.flush()
    return entry, True


def run_due(db: Session, now: datetime | None = None):
    now = (now or datetime.now(TZ)).astimezone(TZ)
    # Every day at 08:00 Beijing time; retries are harmless because the entry key is stable.
    if now.hour >= 8:
        return generate(db, now.date()-timedelta(days=1))
    return None
