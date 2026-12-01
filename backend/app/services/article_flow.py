"""管线里的「图文发布」节点（2026-10-09）：素材 → 一篇文章 → 排进图文发布队列。

和视频生成节点是并列的出口：视频走 create_tasks 出片，图文走 article_posts 发文章。
文章怎么来：
  * as_is：素材本身就是成文的 Markdown——文件夹里的稿子、日报——原样发；
  * ai：让 AI 按素材写一篇原创文章（素材只当参考，不照抄；结尾带来源，并标注 AI 辅助创作）。
发布方式（草稿 / 直接发布）节点里可以单独指定，留 follow 就按设置 article_publish_mode。
"""
from __future__ import annotations

import html as htmllib
import json
import logging
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ArticlePost, Entry, DailyReport
from . import articles, llm
from .file_roots import FILE_ROOTS

logger = logging.getLogger(__name__)

MAX_SOURCE_CHARS = 8000
MAX_FILE_BYTES = 300_000
AI_FOOTER = "> 本文由 AI 辅助创作，内容请自行甄别。"

WRITER_SYSTEM = """你是中文互联网上专栏文章的作者。根据下面给你的素材，写一篇可以直接发布的原创文章。
要求：
1. Markdown 格式。第一行是 `# 标题`（25 字以内，讲清楚这篇说什么，不标题党）。
2. 开头一段交代背景和结论；正文分 3–5 个二级标题（##）展开；结尾一两句话收束。篇幅 800–1500 字。
3. 事实只用素材里有的：数字、人名、产品名、引语都不许编造；素材没说的就别写。
4. 用自己的话重新组织，不要照抄素材里的整句。涉及来源就说明是谁说的、出自哪里。
5. 不要写「作为 AI」之类的话，不要写免责声明，不要在正文里放链接（来源由系统在结尾加）。
6. 最后单独一行写标签，格式：`标签：词1,词2,词3`（3–5 个，每个 2–8 个字，是这个领域常用的话题词）。"""


def has_ai_write(graph: dict | None) -> bool:
    """图里有没有要调模型写文章的图文发布节点（有的话手动「现在跑一次」要交给 worker，不在请求里等）。"""
    return bool(graph) and any(
        n.get("type") == "publish.article" and ((n.get("config") or {}).get("write", "ai") == "ai")
        for n in graph.get("nodes") or []
    )


def _strip_html(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>|</li>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = htmllib.unescape(t)
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def _report_markdown(r: DailyReport) -> tuple[str, str]:
    p = json.loads(r.payload or "{}")
    title = (p.get("headline") or f"每日日报 {r.report_date.isoformat()}").strip()
    lines = [f"# {title}", ""]
    if p.get("overview"):
        lines += [p["overview"], ""]
    for s in p.get("sections") or []:
        lines += [f"## {s['category']}", ""]
        if s.get("summary"):
            lines += [s["summary"], ""]
        for it in s.get("items") or []:
            head = f"[{it['title']}]({it['url']})" if it.get("url") else it["title"]
            tail = "　".join(x for x in (it.get("source"), it.get("note")) if x)
            lines.append(f"- {head}" + (f" —— {tail}" if tail else ""))
        lines.append("")
    if p.get("watchlist"):
        lines += ["## 接下来值得盯的", ""] + [f"- {w}" for w in p["watchlist"]] + [""]
    return title, "\n".join(lines).strip()


def _file_material(item: dict) -> dict:
    meta = FILE_ROOTS.get(item["root"])
    if meta is None:
        raise RuntimeError(f"没有这个根目录：{item['root']}")
    base = meta[1].resolve()
    target = (base / item["path"]).resolve()
    if base != target and base not in target.parents:
        raise RuntimeError("路径跑出了根目录")
    if target.is_dir():
        mds = sorted(p for p in target.rglob("*.md") if not any(part.startswith(".") for part in p.relative_to(target).parts))
        if not mds:
            raise RuntimeError(f"「{item['title']}」文件夹里没有 .md 文件")
        doc = next((p for p in mds if p.parent == target), mds[0])
    else:
        doc = target
    if doc.suffix.lower() not in (".md", ".txt"):
        raise RuntimeError(f"「{doc.name}」不是 Markdown / 文本，发不了文章")
    if doc.stat().st_size > MAX_FILE_BYTES:
        raise RuntimeError(f"「{doc.name}」太大了（超过 {MAX_FILE_BYTES // 1000} KB）")
    rel_dir = doc.parent.relative_to(base).as_posix()
    return {
        "title": item["title"], "markdown": doc.read_text(encoding="utf-8", errors="replace"),
        "source": "", "url": "", "assets_dir": f"{item['root']}:{'' if rel_dir == '.' else rel_dir}",
    }


def material(db: Session, item: dict) -> dict:
    """{title, markdown(成文的才有，否则空), text(给 AI 的素材), source, url, assets_dir}。"""
    kind = item["kind"]
    if kind == "file":
        m = _file_material(item)
        return {**m, "text": m["markdown"]}
    if kind == "daily":
        from datetime import date

        r = db.execute(select(DailyReport).where(DailyReport.report_date == date.fromisoformat(item["day"]))).scalar_one_or_none()
        if r is None or not r.payload:
            raise RuntimeError("这天的日报不在了")
        title, md = _report_markdown(r)
        return {"title": title, "markdown": md, "text": md, "source": "InfoHub 每日日报", "url": "", "assets_dir": ""}
    if kind == "material":
        e = db.get(Entry, item["entry_id"])
        if e is None:
            raise RuntimeError("这篇文章已经被清理了")
        from .webpages import effective_content
        html, text = effective_content(e)
        body = (text or _strip_html(html or "") or e.summary or "").strip()
        if len(body) < 200:
            raise RuntimeError(f"「{(e.title or '')[:30]}」正文太短（{len(body)} 字），写不成文章")
        return {
            "title": e.title or e.title_translated or "", "markdown": "", "text": body[:MAX_SOURCE_CHARS],
            "source": item.get("source") or "", "url": e.url or "", "assets_dir": "",
        }
    raise RuntimeError("这类素材（教程小节）没有可用的正文，图文发布暂不支持")


def ai_write(conf: dict, mat: dict, instruction: str) -> tuple[str, str, list[str]]:
    """(标题, 正文 Markdown, 标签)。正文不含标题行，结尾已带来源和 AI 标注。"""
    system = WRITER_SYSTEM + (f"\n7. 额外要求：{instruction.strip()}" if instruction.strip() else "")
    user = f"素材标题：{mat['title']}\n来源：{mat['source'] or '未知'}\n\n素材正文：\n{mat['text']}"
    raw = llm.chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        # 不设 max_tokens：思考型模型会把额度吃光、返回空（2026-10-09 beatreel 横测）。
        conf, model_key="pain_model", purpose="article", temperature=0.5, timeout=240.0,
    ).strip()
    tags: list[str] = []
    m = re.search(r"^\s*标签[:：]\s*(.+?)\s*$", raw, re.M)
    if m:
        tags = articles.split_tags(m.group(1))
        raw = (raw[: m.start()] + raw[m.end():]).strip()
    t = re.match(r"\s*#\s+(.+)", raw)
    if not t:
        raise RuntimeError("AI 写出来的文章没有标题，丢弃（下次运行会重写）")
    title = t.group(1).strip()
    body = raw[t.end():].strip()
    if len(body) < 300:
        raise RuntimeError(f"AI 写出来的文章太短（{len(body)} 字），丢弃")
    foot = [AI_FOOTER]
    if mat.get("url"):
        foot.insert(0, f"> 素材来源：{mat['source'] or '原文'} {mat['url']}")
    return title, body + "\n\n" + "\n".join(foot) + "\n", tags


def run_node(db: Session, pipe, conf: dict, nid: str, cfg: dict, items: list[dict], msgs: list[str], article_ids: list[int]) -> list[dict]:
    targets = [{"platform": p, "account": a} for p, a in (cfg.get("targets") or {}).items()]
    if not targets:
        raise RuntimeError("还没选要发的平台")
    write = cfg.get("write", "ai")
    mode = cfg.get("mode")
    mode = mode if mode in ("draft", "publish") else None
    fixed_tags = articles.split_tags(str(cfg.get("tags") or ""))
    articles.resolve_targets(db, conf, targets, title="", summary="")  # 平台或账号不对就先报错，别白花一次 AI
    out: list[dict] = []
    skipped = 0
    for item in items:
        slug = f"pipe{pipe.id}-{nid}-{item.get('key')}"[:120]
        if db.execute(select(ArticlePost.id).where(ArticlePost.slug == slug).limit(1)).first():
            skipped += 1
            continue
        try:
            mat = material(db, item)
            if write == "as_is" and mat["markdown"]:
                heading = re.search(r"^\s*#\s+(.+?)\s*$", mat["markdown"], re.M)  # 文稿自带的标题优先，没有才用文件名
                title, body, tags, ai = (heading.group(1) if heading else mat["title"]), mat["markdown"], [], False
            else:
                title, body, tags = ai_write(conf, mat, str(cfg.get("instruction") or ""))
                ai = True
            with db.begin_nested():
                art = articles.create(
                    db, title=title, markdown=body, targets=targets, mode=mode, tags=fixed_tags or tags,
                    origin=f"pipe:{pipe.id}", slug=slug, ai_generated=ai, assets_dir=mat["assets_dir"],
                )
        except Exception as exc:  # noqa: BLE001 -- 一篇写不出来不影响别的
            logger.warning("pipeline %s node %s: article for %s failed: %s", pipe.id, nid, item.get("key"), exc)
            msgs.append(f"「{str(item.get('title'))[:30]}」没排进去：{exc}"[:200])
            continue
        article_ids.append(art.id)
        out.append({"article_id": art.id, "title": art.title, "key": item.get("key")})
    if skipped:
        msgs.append(f"{skipped} 条已经写过了，跳过")
    return out
