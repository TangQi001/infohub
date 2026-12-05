"""发一篇 article_posts 到它选的各个平台（草稿或直接发布，建文章时定好的）。

原来是宿主机工作台助手的 article_publish 动作 → 在 sau 的 venv 里跑 article_cli.py；2026-10-10 起在 browser 容器里
直接跑，登录态从会话保险箱取。结果每个平台一条，写回 article_posts.results。
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from sqlalchemy.orm import Session as DB

from ....config import settings
from ....models import ArticlePost, SocialAccount
from ....services import accounts as acc_svc
from ....services import articles as svc
from ...browser import sessions
from . import PLATFORMS
from .common import Article, PublishError, Session, split_front_matter, summarize

log = logging.getLogger(__name__)
DATA = Path(settings.data_dir)
# 文章记的素材目录是「<根>:<相对路径>」，这里换成 browser 容器里的挂载点（和 services/file_roots.py 同一张表）。
ROOTS = {"uploads": DATA / "uploads", "library": DATA / "library", "factory": DATA / "factory", "wb": DATA / "wb-docs"}


def _assets_dir(ref: str) -> Path | None:
    if not ref:
        return None
    root, _, rel = ref.partition(":")
    base = ROOTS.get(root)
    if base is None:
        raise PublishError(f"文章的素材目录根不认识：{root}")
    target = (base / rel).resolve()
    if base.resolve() != target and base.resolve() not in target.parents:
        raise PublishError("文章的素材目录跑出了根目录")
    return target


def build_article(art: ArticlePost) -> Article:
    md = art.markdown or ""
    if not md.strip():
        raise PublishError("文章正文是空的")
    meta, md = split_front_matter(md)
    title = (art.title or meta.get("title") or meta.get("标题") or "").strip()
    if not title:
        m = re.match(r"\s*#\s+(.+)", md)
        title = m.group(1).strip() if m else ""
    if not title:
        raise PublishError("文章没有标题")
    md = re.sub(r"^\s*#\s+" + re.escape(title) + r"\s*\n+", "", md, count=1)  # 标题单独填，正文开头不再重复
    tags = svc.loads(art.tags, [])
    return Article(
        title=title[:100], markdown=md.strip() + "\n", tags=[str(t)[:20] for t in tags][:5],
        summary=art.summary or summarize(md), cover=art.cover or "",
        assets_dir=_assets_dir(art.assets_dir or ""), original=True, ai_generated=bool(art.ai_generated),
    )


async def check_account(acc: SocialAccount) -> tuple[bool, str]:
    mod = PLATFORMS.get(acc.platform)
    if mod is None:
        return False, f"不是图文平台：{acc.platform}"
    try:
        async with Session(acc.platform, acc.key, sessions.load_state(acc)) as s:
            r = await mod.check(s)
            return bool(r.get("ok")), str(r.get("detail") or "")
    except PublishError as exc:
        return False, str(exc)


async def publish_post(db: DB, aid: int) -> str:
    art = db.get(ArticlePost, aid)
    if art is None:
        return f"没有文章 {aid}"
    art.status = "running"
    db.commit()
    mode = "publish" if art.mode == "publish" else "draft"
    results: list[dict] = []
    try:
        base = build_article(art)
    except PublishError as exc:
        svc.record_result(art, results=[], detail=str(exc))
        db.commit()
        return str(exc)
    for t in svc.loads(art.targets, []):
        plat, key = str(t.get("platform") or ""), str(t.get("account") or "main")
        row = {"platform": plat, "account": key}
        mod = PLATFORMS.get(plat)
        # 标识只在同一个人里唯一（2026-12-05）：图文发布用管理员的发布号。
        acc = next((a for a in acc_svc.owner_accounts(db, None)
                    if a.platform == plat and a.key == key and not acc_svc.is_collect_account(a)), None)
        if mod is None or acc is None:
            results.append({**row, "ok": False, "detail": "不支持的平台" if mod is None else "没有这个账号"})
            continue
        one = Article(**{**base.__dict__, "warnings": []})
        try:
            async with Session(plat, key, sessions.load_state(acc)) as s:
                chk = await mod.check(s)
                if not chk["ok"]:
                    results.append({**row, "ok": False, "detail": chk["detail"] + "，先去账号页重新扫码登录"})
                    continue
                r = await mod.publish(s, one, mode)
                results.append({**row, "ok": r.pop("ok", True), **r})
        except PublishError as exc:
            results.append({**row, "ok": False, "detail": str(exc), "warnings": one.warnings})
        except Exception as exc:  # noqa: BLE001 - 一个平台出错不拖垮别的平台
            log.exception("article %s → %s failed", aid, plat)
            results.append({**row, "ok": False, "detail": f"出错：{type(exc).__name__}: {exc}", "warnings": one.warnings})
    rows = [{k: v for k, v in r.items() if k != "warnings" or v} for r in results]
    svc.record_result(art, results=rows, detail="" if rows else "没有发布目标")
    db.commit()
    return f"文章 {aid}：" + "；".join(f"{r.get('platform')} {'✓' if r.get('ok') else '✗'} {str(r.get('detail', ''))[:60]}" for r in rows)


def results_json(rows: list[dict]) -> str:
    return json.dumps(rows, ensure_ascii=False)
