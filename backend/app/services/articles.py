"""图文发布（2026-10-09）：把一篇文章排进「发到知乎 / CSDN…」的队列。

api/articles.py（网页手发）和 services/flows.py（管线里的「图文发布」节点）都从这里建文章。
真正发文章的是宿主机的工作台助手（ops_runner 的 article_publish 动作 → pipeline/articles）。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ArticlePost, OpsRequest, SocialAccount
from . import accounts as acc
from . import runtime_settings

MODES = ("draft", "publish")


class ArticleError(ValueError):
    """请求本身有问题（平台、账号、正文），消息直接给人看。"""


def loads(text: str | None, default):
    try:
        v = json.loads(text or "")
        return v if isinstance(v, type(default)) else default
    except ValueError:
        return default


def split_tags(raw: str | list | None) -> list[str]:
    items = raw if isinstance(raw, list) else re.split(r"[,，、;；\n]", raw or "")
    out: list[str] = []
    for t in items:
        t = str(t).strip().lstrip("#")[:20]
        if t and t not in out:
            out.append(t)
    return out[:5]


def resolve_targets(db: Session, conf: dict, targets: list[dict], *, title: str, summary: str, mode: str | None = None) -> list[dict]:
    """[{platform, account: key|default|ai|None}] → [{platform, account: 具体 key, name}]。"""
    if not targets:
        raise ArticleError("至少选一个要发的平台")
    acc.ensure_seeded(db)
    out: list[dict] = []
    ask: dict[str, str] = {}  # 平台 → "default" | "ai"
    for t in targets:
        plat = str(t.get("platform") or "")
        if plat not in acc.ARTICLE_PLATFORMS:
            raise ArticleError(f"图文只能发到：{'、'.join(acc.ARTICLE_PLATFORMS.values())}（不认识 {plat or '空'}）")
        if any(o["platform"] == plat for o in out) or plat in ask:
            continue  # 一篇文章在一个平台只发一次
        key = str(t.get("account") or "default")
        if key in ("default", "ai"):
            ask[plat] = key
            continue
        # 标识只在同一个人里唯一（2026-12-05）：图文发布是管理员的，在管理员的发布号里找。
        row = next((a for a in acc.owner_accounts(db, None)
                    if a.platform == plat and a.key == key and not acc.is_collect_account(a)), None)
        if row is None:
            raise ArticleError(f"{acc.ALL_PLATFORMS[plat]}没有叫 {key} 的账号")
        out.append({"platform": plat, "account": row.key, "name": row.name})
    if ask:
        # 选了「AI 按定位挑」的平台按 ai 挑；「默认号」的按规则挑默认。不能都跟全局设置走——
        # 节点里明确选了哪个就是哪个。
        picked: dict[str, dict] = {}
        for how in ("ai", "default"):
            plats = [p for p, h in ask.items() if h == how]
            if plats:
                picked.update(acc.route(db, conf, title=title, summary=summary, kind="article", platforms=plats, mode=how))
        for plat in ask:
            p = picked[plat]
            if p["id"] is None:
                raise ArticleError(f"{acc.ALL_PLATFORMS[plat]}还没有账号：到「自媒体账号」添加一个并扫码登录")
            out.append({"platform": plat, "account": p["key"], "name": p["name"]})
    return out


def create(
    db: Session, *, title: str, markdown: str, targets: list[dict], mode: str | None = None, tags=None,
    summary: str = "", cover: str = "", assets_dir: str = "", origin: str = "manual", slug: str = "",
    ai_generated: bool = False,
) -> ArticlePost:
    title, markdown = title.strip(), markdown.strip()
    if not markdown:
        raise ArticleError("文章正文是空的")
    if not title:
        m = re.match(r"\s*#\s+(.+)", markdown)
        title = m.group(1).strip() if m else ""
    if not title:
        raise ArticleError("文章需要一个标题")
    conf = runtime_settings.load(db)
    mode = mode or str(conf.get("article_publish_mode") or "draft")
    if mode not in MODES:
        raise ArticleError("发布方式只能是 draft 或 publish")
    tag_list = split_tags(tags) or split_tags(str(conf.get("article_default_tags") or ""))
    resolved = resolve_targets(db, conf, targets, title=title, summary=summary or markdown[:300])
    art = ArticlePost(
        title=title[:200], markdown=markdown, tags=json.dumps(tag_list, ensure_ascii=False), summary=summary.strip(),
        cover=cover, assets_dir=assets_dir, mode=mode, targets=json.dumps(resolved, ensure_ascii=False),
        status="pending", origin=origin, slug=slug, ai_generated=ai_generated,
    )
    db.add(art)
    db.flush()
    queue(db, art)
    return art


def queue(db: Session, art: ArticlePost) -> OpsRequest:
    """排给宿主机助手发。同一篇已经在排队/在跑就不重复排。"""
    raw = json.dumps({"id": art.id}, ensure_ascii=False, sort_keys=True)
    same = db.execute(
        select(OpsRequest).where(
            OpsRequest.action == "article_publish", OpsRequest.payload == raw, OpsRequest.status.in_(["pending", "running"])
        )
    ).scalars().first()
    if same is not None:
        return same
    art.status, art.detail, art.finished_at = "pending", "", None
    r = OpsRequest(action="article_publish", payload=raw, status="pending")
    db.add(r)
    db.flush()
    return r


def record_result(art: ArticlePost, *, results: list[dict], detail: str = "") -> None:
    ok = [r for r in results if r.get("ok")]
    art.results = json.dumps(results, ensure_ascii=False)
    art.status = "done" if results and len(ok) == len(results) else "partial" if ok else "failed"
    art.detail = detail[:2000]
    art.finished_at = datetime.now(timezone.utc)


def out(a: ArticlePost, *, full: bool = False) -> dict:
    d = {
        "id": a.id, "title": a.title, "tags": loads(a.tags, []), "summary": a.summary, "mode": a.mode,
        "targets": loads(a.targets, []), "status": a.status, "results": loads(a.results, []), "detail": a.detail,
        "origin": a.origin, "slug": a.slug, "ai_generated": bool(a.ai_generated), "chars": len(a.markdown or ""),
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "finished_at": a.finished_at.isoformat() if a.finished_at else None,
    }
    if full:
        d.update(markdown=a.markdown, cover=a.cover, assets_dir=a.assets_dir)
    return d
