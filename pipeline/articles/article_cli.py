#!/usr/bin/env python3
"""图文发布命令行（在 sau 的 venv 里跑，见 common.py）。

    article_cli.py check   --platform zhihu --account main
    article_cli.py publish --job job.json

job.json：
    {"title": "…", "markdown": "…" 或 "markdown_file": "路径", "tags": ["AI"], "summary": "", "cover": "",
     "assets_dir": "图片所在目录", "mode": "draft" | "publish", "original": true,
     "targets": [{"platform": "zhihu", "account": "main"}, …]}

最后一行总是 `RESULT {json}`，退出码 0 表示命令本身跑完了（单个平台失败写在 results 里）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from articles import PLATFORMS  # noqa: E402
from articles.common import Article, PublishError, Session, split_front_matter, summarize  # noqa: E402


def out(obj: dict, code: int = 0) -> int:
    print("RESULT " + json.dumps(obj, ensure_ascii=False), flush=True)
    return code


async def do_check(args) -> int:
    mod = PLATFORMS.get(args.platform)
    if not mod:
        return out({"ok": False, "detail": f"不支持的平台 {args.platform}"}, 2)
    try:
        async with Session(args.platform, args.account) as s:
            return out(await mod.check(s))
    except PublishError as exc:
        return out({"ok": False, "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return out({"ok": False, "detail": f"检查出错：{exc}"})


def build_article(job: dict) -> Article:
    md = job.get("markdown")
    if md is None and job.get("markdown_file"):
        md = Path(job["markdown_file"]).read_text(encoding="utf-8")
    if not md or not md.strip():
        raise PublishError("文章正文是空的")
    meta, md = split_front_matter(md)
    title = (job.get("title") or meta.get("title") or meta.get("标题") or "").strip()
    if not title:
        m = re.match(r"\s*#\s+(.+)", md)
        title = m.group(1).strip() if m else ""
    if not title:
        raise PublishError("文章没有标题")
    md = re.sub(r"^\s*#\s+" + re.escape(title) + r"\s*\n+", "", md, count=1)  # 标题单独填，正文开头不再重复
    tags = job.get("tags") or [t.strip() for t in re.split(r"[,，、]", meta.get("tags") or meta.get("标签") or "") if t.strip()]
    assets = job.get("assets_dir") or (str(Path(job["markdown_file"]).parent) if job.get("markdown_file") else "")
    return Article(
        title=title[:100], markdown=md.strip() + "\n", tags=[str(t)[:20] for t in tags][:5],
        summary=job.get("summary") or summarize(md), cover=job.get("cover") or "",
        assets_dir=Path(assets) if assets else None, original=bool(job.get("original", True)), ai_generated=bool(job.get("ai_generated")),
    )


async def do_publish(args) -> int:
    job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    mode = "publish" if job.get("mode") == "publish" else "draft"
    results = []
    try:
        base = build_article(job)
    except PublishError as exc:
        return out({"ok": False, "detail": str(exc), "results": []})
    for t in job.get("targets") or []:
        plat, acct = t.get("platform", ""), t.get("account") or "main"
        mod = PLATFORMS.get(plat)
        row = {"platform": plat, "account": acct}
        if not mod:
            results.append({**row, "ok": False, "detail": f"不支持的平台 {plat}"})
            continue
        art = Article(**{**base.__dict__, "warnings": []})
        try:
            async with Session(plat, acct) as s:
                chk = await mod.check(s)
                if not chk["ok"]:
                    results.append({**row, "ok": False, "detail": chk["detail"] + "，先去账号页重新扫码登录"})
                    continue
                r = await mod.publish(s, art, mode)
                results.append({**row, "ok": r.pop("ok", True), **r})
        except PublishError as exc:
            results.append({**row, "ok": False, "detail": str(exc), "warnings": art.warnings})
        except Exception as exc:  # noqa: BLE001
            results.append({**row, "ok": False, "detail": f"出错：{type(exc).__name__}: {exc}", "warnings": art.warnings})
    return out({"ok": all(r["ok"] for r in results) and bool(results), "mode": mode, "title": base.title, "results": results})


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--platform", required=True)
    c.add_argument("--account", default="main")
    p = sub.add_parser("publish")
    p.add_argument("--job", required=True)
    args = ap.parse_args()
    return asyncio.run(do_check(args) if args.cmd == "check" else do_publish(args))


if __name__ == "__main__":
    sys.exit(main())
