"""Telegram · AI 汇总：Telegram 群消息的 AI 汇总，作为一个订阅模块放进「Telegram」分组。

之前它是侧栏「模块」里的一个数据插件页（telegram-intelligence），和订阅源是两套东西（issue #5）。
现在它和别的信息一样是一个订阅源：每一轮汇总是分组里的一篇文章。

数据流
  · WorkBuddy 每六小时把汇总推进数据插件 telegram-intelligence 的 `latest` 条目
    （POST /api/plugins/telegram-intelligence/items，老的写入方式不变）；
  · api/plugins.py 在写入后调 `on_plugin_items()`：这里把这一轮汇总变成「Telegram」分组里的一篇文章
    （同一个时间窗口重复推只更新那一篇）；
  · 数据插件本身留着当数据通道，但从侧栏收起来（config.sidebar=false），不再算一个「模块」入口。
也能手动补：`docker exec -i infohub-api-1 python -m app.services.telegram_summary sync`（把已有的最新一轮补进分组）。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Entry, Feed, FeedKind, Folder, PluginItem, PluginState
from . import tenancy

PLUGIN_ID = "telegram_summary"          # 本模块的插件清单（plugins/telegram_summary.py）
DATA_PLUGIN = "telegram-intelligence"   # 外部汇总往里推数据的数据插件
ITEM_KEY = "latest"
SOURCE = "telegram:summary"
FOLDER = "Telegram"
TITLE = "Telegram · AI 汇总"
AUTHOR = "WorkBuddy"
TZ = ZoneInfo("Asia/Shanghai")
LINK = re.compile(r"^https://t\.me/[A-Za-z0-9_]{3,32}/[1-9]\d*$")


def _clip(value, n: int) -> str:
    return value.strip()[:n] if isinstance(value, str) else ""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_feed(db: Session) -> Feed:
    """找到或建好本模块的 push 源，挂到主管理员名下、放进「Telegram」分组。"""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.pg_advisory_xact_lock(81008324)))
    feed = db.scalar(select(Feed).where(Feed.kind == FeedKind.push, Feed.external_id == SOURCE))
    if feed:
        tenancy.ensure_admin_subscription(db, feed, FOLDER)
        return feed
    admin = tenancy.primary_admin_id(db)
    if not db.scalar(select(Folder).where(Folder.name == FOLDER, Folder.owner_id == admin)):
        db.add(Folder(owner_id=admin, name=FOLDER, icon="", sort_order=10))
        db.flush()
    feed = Feed(kind=FeedKind.push, external_id=SOURCE, title=TITLE, folder=FOLDER,
                is_active=True, pain_scan=False, site_url=None)
    db.add(feed)
    db.flush()
    tenancy.ensure_admin_subscription(db, feed, FOLDER)
    return feed


def _parse(value) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _amount(row: dict) -> float:
    try:
        return float(str((row.get("order") or {}).get("amount") or "").replace(",", ""))
    except ValueError:
        return float("inf")


def _evidence(row: dict) -> str:
    links = [e for e in (row.get("evidence") or []) if isinstance(e, dict) and LINK.match(str(e.get("url") or ""))][:3]
    if not links:
        return ""
    return "（原帖：" + "、".join(
        f'<a href="{escape(e["url"])}" rel="noopener noreferrer">{escape(_clip(e.get("source"), 40) or "原帖")}</a>'
        for e in links) + "）"


def _groups(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(_clip((row.get("order") or {}).get("group"), 60) or "未分组", []).append(row)
    return [(name, sorted(items, key=_amount)) for name, items in out.items()]


def _li(head: str, mid: str, value: str, note: str, row: dict) -> str:
    bits = [f"<b>{escape(_clip(head, 80) or '未署名来源')}</b>"]
    if mid:
        bits.append(escape(_clip(mid, 120)))
    if value:
        bits.append(f"<b>{escape(_clip(value, 60))}</b>")
    out = " · ".join(bits)
    if _clip(row.get("advertiser"), 60):
        out += f"（发帖人 {escape(_clip(row['advertiser'], 60))}）"
    if note:
        out += f"：{escape(_clip(note, 300))}"
    return f"<li>{out}{_evidence(row)}</li>"


def render(data: dict) -> tuple[str, str]:
    """一轮汇总 → (HTML, 纯文本)。三类：中转站倍率、优惠与低价卡网、AI 新动态。"""
    sections = data.get("sections") if isinstance(data.get("sections"), dict) else {}
    start, end = _parse(data.get("start")), _parse(data.get("end"))
    window = f"{start.astimezone(TZ):%m-%d %H:%M} – {end.astimezone(TZ):%m-%d %H:%M}（北京时间）" if start and end else ""
    parts = [f"<p>{escape(window)}{' · 模型 ' + escape(_clip(data.get('model'), 60)) if data.get('model') else ''}</p>",
             f"<p>已配置 {int(data.get('configured') or 0)} 个公开来源，本轮 {int(data.get('active') or 0)} 个有消息；"
             f"窗口内收到 {int(data.get('received') or 0)} 条，抽样 {int(data.get('sampled') or 0)} 条送审。"
             "倍率和报价都是群消息自报，未独立核验。</p>"]
    misses = int(data.get("batches") or 0) - int(data.get("completed") or 0)
    if misses > 0:
        parts.append(f"<p>本轮有 {misses} 批未完成，以下是部分结果。</p>")
    relays = [r for r in sections.get("relays") or [] if isinstance(r, dict)]
    if relays:
        parts.append(f"<h2>站点与模型倍率 · {len(relays)}</h2>")
        for name, rows in _groups(relays):
            parts.append(f"<h3>{escape(name)}</h3><ul>" + "".join(
                _li(r.get("station"), r.get("model"), r.get("multiplier"), r.get("note"), r) for r in rows) + "</ul>")
    deals = [r for r in sections.get("deals") or [] if isinstance(r, dict)]
    if deals:
        parts.append(f"<h2>优惠与低价卡网 · {len(deals)}</h2>")
        for name, rows in _groups(deals):
            parts.append(f"<h3>{escape(name)}</h3><ul>" + "".join(
                _li(r.get("shop"), r.get("item"), r.get("price"), r.get("note"), r) for r in rows) + "</ul>")
    news = [r for r in sections.get("news") or [] if isinstance(r, dict)]
    if news:
        parts.append(f"<h2>AI 新动态 · {len(news)}</h2><ul>" + "".join(
            f"<li><b>{escape(_clip(r.get('title'), 120))}</b>：{escape(_clip(r.get('summary'), 300))}{_evidence(r)}</li>"
            for r in news) + "</ul>")
    if not (relays or deals or news):
        parts.append("<p>本轮没有足够证据的线索。</p>")
    html = "".join(parts)
    return html, re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", html)).strip()


def ingest(db: Session, data: dict) -> dict:
    """写入一轮汇总（`latest` 条目的 data）。同一个时间窗口（end）只有一篇，重复写入就更新它。"""
    if not isinstance(data, dict):
        raise ValueError("汇总数据要是一个对象")
    end = _parse(data.get("end"))
    if end is None:
        raise ValueError("汇总缺少 end（时间窗口结束时间）")
    feed = ensure_feed(db)
    html, text = render(data)
    ext = f"telegram-summary:{end.astimezone(timezone.utc):%Y%m%dT%H%M}"
    title = f"{TITLE} · {end.astimezone(TZ):%m-%d %H:%M}"
    entry = db.scalar(select(Entry).where(Entry.feed_id == feed.id, Entry.external_id == ext))
    now = _now()
    created = entry is None
    if created:
        # translated_at 先填上：内容本来就是中文，不用交给后台翻译。
        entry = Entry(feed_id=feed.id, external_id=ext, title=title, author=AUTHOR, content_html=html,
                      content_text=text, summary=None, published_at=end, translated_at=now)
        db.add(entry)
    else:
        entry.title, entry.content_html, entry.content_text = title, html, text
    feed.last_fetched_at, feed.last_error = now, None
    db.flush()
    return {"entry_id": entry.id, "feed_id": feed.id, "created": created, "title": title}


def _hide_data_plugin(db: Session) -> None:
    """数据插件只当数据通道：从侧栏「模块」里收起来。"""
    row = db.get(PluginState, DATA_PLUGIN)
    if row is None or not row.custom:
        return
    try:
        conf = json.loads(row.config or "{}")
    except ValueError:
        conf = {}
    if conf.get("sidebar") is False:
        return
    row.config = json.dumps({**conf, "sidebar": False}, ensure_ascii=False)
    from .. import plugins
    plugins.invalidate()


def on_plugin_items(db: Session, plugin_id: str, items) -> dict | None:
    """数据插件写入后的钩子（api/plugins.py）：telegram-intelligence 的 `latest` 同步成分组里的文章。

    本模块的插件关掉了就什么也不做；这里出任何错都不能影响数据插件自己的写入。
    """
    if plugin_id != DATA_PLUGIN:
        return None
    from .. import plugins
    if not plugins.enabled(PLUGIN_ID, db):
        return None
    for item in items:
        if getattr(item, "key", "") != ITEM_KEY or not isinstance(getattr(item, "data", None), dict):
            continue
        try:
            out = ingest(db, item.data)
            _hide_data_plugin(db)
            return out
        except ValueError:
            return None
    return None


def sync(db: Session) -> dict:
    """把数据插件里已有的最新一轮补进分组（第一次上线、或开关重开之后用）。"""
    row = db.scalar(select(PluginItem).where(PluginItem.plugin_id == DATA_PLUGIN, PluginItem.key == ITEM_KEY))
    if row is None:
        raise LookupError("数据插件里还没有汇总")
    out = ingest(db, json.loads(row.data or "{}"))
    _hide_data_plugin(db)
    return out


def _cli(argv: list[str]) -> int:
    from ..db import SessionLocal, engine
    from ..models import Base

    Base.metadata.create_all(engine)
    cmd = argv[0] if argv else ""
    with SessionLocal() as db:
        if cmd == "sync":
            out = sync(db)
        elif cmd == "ingest":
            out = ingest(db, json.loads(sys.stdin.read() or "{}"))
        else:
            print("用法: python -m app.services.telegram_summary sync|ingest（ingest 从 stdin 读一轮汇总 JSON）", file=sys.stderr)
            return 2
        db.commit()
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(_cli(sys.argv[1:]))
    except (ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)
