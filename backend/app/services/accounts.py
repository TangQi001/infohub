"""自媒体账号（2026-10-05）：每个平台可以有好几个号，出片后按规则或让 AI 挑发到哪个号。

2026-10-10 起登录态加密存在这一行的 session_enc 里（services/vault.py），扫码登录、检查登录、发布
都由 browser 容器（app/modules/browser、app/modules/publish）去跑，不再经过 social-auto-upload。
每个号属于一个用户（owner_id）：成员的内容只发成员自己的号，管理员的内容发管理员的号（owner_id 为空的
老号算管理员的）——这条规则只在 owner_accounts() 里写一次，接口和发布队列都用它。

**一条视频在一个平台上只发一个号**：发布结果按平台记（create_tasks.publish_results[平台]）。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import SocialAccount, User
from . import llm

logger = logging.getLogger(__name__)

# 分发器（tuoken tools/dispatcher.mjs）能发的就这四个；sau 还认视频号、微博等，但上传参数不一样，没接。
PLATFORMS: dict[str, str] = {
    "douyin": "抖音",
    "xiaohongshu": "小红书",
    "kuaishou": "快手",
    "bilibili": "B 站",
}
# 图文平台（2026-10-09）：发文章，不是发视频。账号管理页和视频的放在一起，但视频管线、稿件台「通过」
# 弹窗只认上面的 PLATFORMS；文章走 api/articles.py。登录态同样在 sau 的 cookies/ 里。
ARTICLE_PLATFORMS: dict[str, str] = {
    "zhihu": "知乎",
    "csdn": "CSDN",
}
# 采集号（2026-12-03）：只拿来抓内容，不发布。X 登录好后 auth_token 自动写进 x_search_auth_token，
# 推特账号和 X 搜索都用它（modules/browser/login.py 的 _finish）。设置里「信息渠道 → 社交媒体」管它。
COLLECT_PLATFORMS: dict[str, str] = {
    "x": "X（推特）",
}
PUBLISH_PLATFORMS: dict[str, str] = {**PLATFORMS, **ARTICLE_PLATFORMS}
ALL_PLATFORMS: dict[str, str] = {**PUBLISH_PLATFORMS, **COLLECT_PLATFORMS}


def is_collect_account(a: SocialAccount) -> bool:
    """采集用的号：X 采集号，或者各平台标识为 radar 的搜索号。从不拿来发布。"""
    return a.platform in COLLECT_PLATFORMS or a.key == SEARCH_KEY


def platform_media(pid: str) -> str:
    return "video" if pid in PLATFORMS else "article" if pid in ARTICLE_PLATFORMS else "collect"
# 内容类型 = CreateHub 任务的 kind。账号可以只收某几类（教程号只发教程片）。
KINDS: dict[str, str] = {
    "material": "素材视频",
    "daily": "日报视频",
    "tutorial": "教程视频",
    "upload": "上传素材包",
    "file": "文件做的",
    "article": "图文文章",
}
KEY_RE = re.compile(r"[a-z0-9_-]{1,32}")
SEARCH_KEY = "radar"  # 和 modules/browser/platforms.SEARCH_KEY 一致


def loads(text: str | None, default: Any) -> Any:
    try:
        v = json.loads(text or "")
        return v if isinstance(v, type(default)) else default
    except ValueError:
        return default


def account_out(a: SocialAccount) -> dict:
    return {
        "id": a.id,
        "platform": a.platform,
        "platform_label": ALL_PLATFORMS.get(a.platform, a.platform),
        "key": a.key,
        "name": a.name,
        "note": a.note or "",
        "kinds": loads(a.kinds, []),
        "tags": loads(a.tags, []),
        "auto": bool(a.auto),
        "is_default": bool(a.is_default),
        "logged_in": a.logged_in,
        "checked_at": a.checked_at.isoformat() if a.checked_at else None,
        "detail": a.detail or "",
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "owner_id": a.owner_id,
        # 保险箱里有没有这个号的登录态（不回传登录态本身）。
        "has_session": bool(a.session_enc),
        "session_at": a.session_at.isoformat() if a.session_at else None,
    }


def owner_accounts(db: Session, owner_id: int | None) -> list[SocialAccount]:
    """某个人的内容能用的号：成员 → 成员自己的；管理员 / 没主人 → 管理员的（owner_id 为空或属于某个管理员）。"""
    rows = list(db.execute(select(SocialAccount).order_by(SocialAccount.id)).scalars())
    if owner_id is not None:
        owner = db.get(User, owner_id)
        if owner is None or owner.role != "admin":
            return [a for a in rows if a.owner_id == owner_id]
    admins = {u.id for u in db.execute(select(User).where(User.role == "admin")).scalars()}
    return [a for a in rows if a.owner_id is None or a.owner_id in admins]


def ensure_seeded(db: Session) -> None:
    """表是空的时候，按服务器上已有的四个 cookie（<平台>_main.json）建四个「主账号」。

    一直以来分发器都用 main 发；先把它们摆出来，老的行为在网页上看得见，而不是藏在后面。
    """
    if db.execute(select(SocialAccount.id).limit(1)).first():
        return
    for plat in PLATFORMS:
        db.add(SocialAccount(platform=plat, key="main", name="主账号", is_default=True, auto=True))
    db.flush()


def route(
    db: Session, conf: dict, *, title: str, summary: str = "", kind: str = "", platforms: list[str], mode: str | None = None,
    accounts: list[SocialAccount] | None = None, owner_id: int | None = None,
) -> dict:
    """一条视频在每个平台上发哪个号。

    先按规则筛：参与自动发布的、内容类型对得上的（账号没选内容类型就是什么都收）。
    筛完只剩一个就是它；还剩几个：mode=ai 让模型按账号定位挑，否则挑默认号。
    一个都不剩就退回这个平台的默认号，再没有就是 main——和以前的行为一样。
    返回 {平台: {id, key, name, reason}}。
    """
    mode = mode or str(conf.get("createhub_account_route") or "default")
    # accounts：只在这些号里挑（发布队列按内容的主人先筛过，2026-10-10）；不给就是全部。
    if accounts is None:
        accounts = list(db.execute(select(SocialAccount).order_by(SocialAccount.id)).scalars())
    out: dict[str, dict] = {}
    ask: dict[str, list[SocialAccount]] = {}
    for plat in platforms:
        # 搜索号（key=radar，需求雷达拿它去搜）从不拿来发布：搜得多了被风控，别连累发出去的内容。
        mine = [a for a in accounts if a.platform == plat and a.key != SEARCH_KEY]
        cands = [a for a in mine if a.auto and (not loads(a.kinds, []) or kind in loads(a.kinds, []))]
        default = next((a for a in mine if a.is_default), None)
        if len(cands) == 1:
            a = cands[0]
            out[plat] = {"id": a.id, "key": a.key, "name": a.name, "reason": "这个平台只有它对得上"}
        elif cands and mode == "ai":
            ask[plat] = cands
        elif cands:
            a = next((c for c in cands if c.is_default), cands[0])
            out[plat] = {"id": a.id, "key": a.key, "name": a.name, "reason": "默认号" if a.is_default else "规则筛出的第一个"}
        elif default:
            out[plat] = {"id": default.id, "key": default.key, "name": default.name, "reason": "没有对得上的号，用默认号"}
        else:
            out[plat] = {"id": None, "key": "main", "name": "main", "reason": "这个平台还没建账号，用 main"}

    if ask:
        picked = _ai_pick(conf, title=title, summary=summary, kind=kind, ask=ask, owner_id=owner_id)
        for plat, cands in ask.items():
            key, reason = picked.get(plat, (None, ""))
            a = next((c for c in cands if c.key == key), None)
            if a is None:
                a = next((c for c in cands if c.is_default), cands[0])
                reason = reason or "AI 没给出能用的选择，用默认号"
            out[plat] = {"id": a.id, "key": a.key, "name": a.name, "reason": reason or "AI 挑的"}
    return out


AI_SYSTEM = """你在给短视频挑发布账号。每个平台给了几个候选账号，各有定位和属性。
按视频的内容挑最合适的那个号：内容方向、受众、风格对得上的优先；都差不多就挑定位最宽泛的。
只输出 JSON：{"平台名": {"key": "账号 key", "reason": "一句话理由"}}"""


def _ai_pick(conf: dict, *, title: str, summary: str, kind: str, ask: dict[str, list[SocialAccount]], owner_id: int | None = None) -> dict[str, tuple[str, str]]:
    lines = [f"视频标题：{title}", f"内容类型：{KINDS.get(kind, kind or '未知')}"]
    if summary:
        lines.append(f"内容摘要：{summary[:1500]}")
    for plat, cands in ask.items():
        lines.append(f"\n## {plat}（{ALL_PLATFORMS.get(plat, plat)}）")
        for a in cands:
            tags = "，".join(f"{k}={v}" if v else k for k, v in loads(a.tags, []))
            lines.append(f"- key={a.key} 名字={a.name} 定位={a.note or '（没写）'}{f' 属性：{tags}' if tags else ''}")
    try:
        raw = llm.chat(
            [{"role": "system", "content": AI_SYSTEM}, {"role": "user", "content": "\n".join(lines)}],
            conf, owner_id=owner_id, model_key="pain_model", purpose="account_route", temperature=0.1, timeout=90.0,
        )
        data = llm.parse_json(raw)
    except llm.LLMUnavailable as exc:
        logger.warning("account routing by AI failed: %s", exc)
        return {}
    out: dict[str, tuple[str, str]] = {}
    if isinstance(data, dict):
        for plat, v in data.items():
            if isinstance(v, dict) and isinstance(v.get("key"), str):
                out[plat] = (v["key"], str(v.get("reason") or "")[:200])
    return out
