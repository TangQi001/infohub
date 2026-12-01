"""Pain-point scoring.

A community feed is mostly noise with a few people describing, in their own
words, something that costs them money or hours every week. This layer reads
each post and answers four questions:

    是不是真痛点     is someone actually blocked, or just musing
    有没有人在付费   is there evidence money already moves for this
    有多严重         how badly and how often does it bite
    你能不能做       could one person ship a first version

The composite score is computed here, not by the model. Asking a model for a
0-100 rating gets you a number that drifts between batches and clusters at 70;
asking it for four bounded judgements and doing the arithmetic yourself gets a
ranking that means the same thing on Tuesday as it did on Monday.

Scoring is opt-in per feed (`Feed.pain_scan`), because running it over the whole
timeline would spend tokens deciding that a release note is not a pain point.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Entry, Feed
from .llm import LLMUnavailable, chat, parse_json

logger = logging.getLogger(__name__)

MAX_ITEM_CHARS = 2200

SYSTEM_PROMPT = """你是给独立开发者做选题的分析师。用户会给你若干条社区帖子，
逐条判断它是不是一个值得做产品的真痛点。

对每一条，只依据帖子本身的内容判断，不要脑补帖子没说的东西。

输出一个 JSON 数组，每个元素对应一条帖子，字段如下：

  id                原样回填给你的编号，必须一一对应
  is_pain           true/false。抱怨、求推荐、描述具体卡点算 true；
                    单纯的新闻、宣传、招聘、炫耀成绩、纯技术讨论算 false
  who               谁在痛，一句话（例如「做跨境电商的小团队运营」）
  one_liner         这个痛是什么，一句中文说清，不要复述标题
  severity          1-5，痛得多厉害。1=有点烦，5=直接卡住生意
  frequency         1-5，多常发生。1=一年碰上一次，5=每天都要面对
  paying            1-5，有没有人已经在为它花钱。
                    1=没有任何迹象，3=帖子里提到在用付费工具或外包，
                    5=明确说了在付多少钱或现有方案太贵
  paying_evidence   支撑 paying 打分的原文依据，中文转述。没有就写「无」
  existing          帖子里提到的现有解法，字符串数组。没有就给空数组
  buildable         1-5，一个人能不能做出第一版。
                    1=需要牌照/重资产/大量数据积累，5=一个周末能出可用版本
  buildable_why     一句话说明 buildable 的理由，含要害的技术或资源门槛
  opportunity       如果要做，切入点是什么，一句话。is_pain 为 false 时写「无」

is_pain 为 false 时，severity / frequency / paying / buildable 一律给 1。
只输出 JSON 数组，不要任何解释文字，不要代码围栏。"""

# What each judgement is worth. Money and pain outweigh convenience: a severe,
# well-funded problem you cannot build is still worth seeing, a trivial one you
# could build in a weekend mostly is not.
WEIGHTS = {"severity": 0.30, "frequency": 0.20, "paying": 0.30, "buildable": 0.20}

_REQUIRED = ("is_pain", "severity", "frequency", "paying", "buildable")


def composite(verdict: dict) -> int:
    """0-100 from the four bounded judgements. 0 when it is not a pain point."""
    if not verdict.get("is_pain"):
        return 0
    total = 0.0
    for key, weight in WEIGHTS.items():
        raw = verdict.get(key, 1)
        try:
            value = min(5, max(1, int(raw)))
        except (TypeError, ValueError):
            value = 1
        total += weight * value
    return round(total / 5 * 100)


def _prompt_for(rows: list[tuple[Entry, str]]) -> str:
    blocks = []
    for entry, feed_title in rows:
        from .webpages import effective_content
        _, text = effective_content(entry)
        body = (text or entry.title or "").strip()[:MAX_ITEM_CHARS]
        blocks.append(
            f"### 编号 {entry.id}\n来源：{feed_title}\n标题：{entry.title}\n正文：\n{body or '（无正文）'}"
        )
    return "\n\n".join(blocks)


def score_batch(rows: list[tuple[Entry, str]], conf: dict) -> dict[int, dict]:
    """Score one batch. Returns verdicts keyed by entry id; missing ids are not
    an error here -- the caller decides whether to retry them."""
    if not rows:
        return {}

    raw = chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _prompt_for(rows)},
        ],
        conf,
        model_key="pain_model",
        purpose="pain",
        temperature=0.1,
        timeout=180.0,
    )
    parsed = parse_json(raw)
    if not isinstance(parsed, list):
        raise LLMUnavailable(f"打分结果不是数组：{str(parsed)[:200]}")

    wanted = {entry.id for entry, _ in rows}
    verdicts: dict[int, dict] = {}
    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            entry_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if entry_id not in wanted:
            continue
        if any(key not in item for key in _REQUIRED):
            continue
        item["score"] = composite(item)
        verdicts[entry_id] = item
    return verdicts


def score_pending(db: Session, conf: dict, *, limit: int, batch: int) -> dict[str, int]:
    """Walk the unscored backlog on feeds that opted in, newest first."""
    rows = db.execute(
        select(Entry, Feed.title)
        .join(Feed, Feed.id == Entry.feed_id)
        .where(Entry.pain_at.is_(None), Feed.pain_scan.is_(True))
        .order_by(Entry.published_at.desc())
        .limit(limit)
    ).all()
    if not rows:
        return {"scored": 0, "missed": 0}

    scored = missed = 0
    now = datetime.now(timezone.utc)

    for start in range(0, len(rows), batch):
        chunk = [(entry, title) for entry, title in rows[start : start + batch]]
        try:
            verdicts = score_batch(chunk, conf)
        except LLMUnavailable as exc:
            # Same rule as auto-translate: leave pain_at NULL so the batch comes
            # back next pass, and stop pushing at something that just refused.
            logger.warning("pain scoring stopped after failure: %s", exc)
            break

        for entry, _ in chunk:
            verdict = verdicts.get(entry.id)
            if verdict is None:
                # The model skipped it. Mark it done with an explicit note
                # rather than leaving it to be re-bought forever -- one silent
                # omission should not become a permanent line item.
                entry.pain_at = now
                entry.pain_score = 0
                entry.pain_json = json.dumps(
                    {"is_pain": False, "one_liner": "模型未返回该条的判定", "score": 0},
                    ensure_ascii=False,
                )
                missed += 1
                continue
            entry.pain_at = now
            entry.pain_score = int(verdict["score"])
            entry.pain_json = json.dumps(verdict, ensure_ascii=False)
            scored += 1

    if scored or missed:
        logger.info("pain scoring pass: scored=%d missed=%d", scored, missed)
    return {"scored": scored, "missed": missed}


def pending_count(db: Session) -> int:
    return (
        db.scalar(
            select(func.count(Entry.id))
            .select_from(Entry)
            .join(Feed, Feed.id == Entry.feed_id)
            .where(Entry.pain_at.is_(None), Feed.pain_scan.is_(True))
        )
        or 0
    )
