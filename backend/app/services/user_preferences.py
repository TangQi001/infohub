"""User preferences affect only that user's next task; global limits remain authoritative."""
import json
from sqlalchemy import select
from . import runtime_settings
from ..models import UserPreference, AIProvider, User, SocialAccount

ALLOWED = {"createhub_beatreel_template", "createhub_beatreel_aspect", "ai_model", "pain_model",
           "publish_window", "publish_min_gap_minutes", "publish_daily_cap",
           # 外部 Agent（services/ai_jobs.py）：site = 用站点模型；my_agent = 我触发的 AI 交给我自己的执行器。
           "ai_backend", "ai_agent_kind"}
MEMBER_NODES = {"trigger.manual", "trigger.schedule", "source.uploads", "filter.limit",
                "filter.daily_quota", "filter.keywords", "filter.ai_pick", "generate.video",
                "review.gate", "publish.accounts"}

def read(db, uid):
    row = db.get(UserPreference, uid) if uid else None
    try:
        data = json.loads(row.preferences) if row else {}
    except ValueError:
        data = {}
    return {k: v for k, v in data.items() if k in ALLOWED} if isinstance(data, dict) else {}

def effective(db, conf, uid):
    return {**conf, **read(db, uid)}

def models(db):
    out = []
    for p in db.execute(select(AIProvider).where(AIProvider.enabled.is_(True))).scalars():
        try:
            names = json.loads(p.models or "[]")
        except ValueError:
            names = []
        out.extend(f"{p.name}/{name}" for name in names if isinstance(name, str))
    return out

def save(db, uid, data, *, partial=False):
    if not uid:
        raise ValueError("Runner has no personal preferences")
    if set(data) - ALLOWED:
        raise ValueError("Unknown preference")
    # Serialize writes even when a user has not created a preference row yet.
    db.execute(select(User.id).where(User.id == uid).with_for_update()).scalar_one()
    clean = {}
    available = set(models(db))
    for key, value in data.items():
        if key in ('publish_min_gap_minutes', 'publish_daily_cap'):
            if value == '':
                continue
            try:
                number = int(str(value))
            except (ValueError, TypeError):
                raise ValueError('发布节奏必须是整数')
            if number < 0 or number > (1440 if key == 'publish_min_gap_minutes' else 1000):
                raise ValueError('发布节奏超出范围')
            clean[key] = number
            continue
        if key == 'publish_window' and value:
            from datetime import datetime
            try:
                start, end = str(value).split('-')
                datetime.strptime(start, '%H:%M'); datetime.strptime(end, '%H:%M')
            except ValueError:
                raise ValueError('发布时间窗写成 HH:MM-HH:MM')
        if not isinstance(value, str) or len(value) > 160:
            raise ValueError("Invalid preference value")
        value = value.strip()
        if key == "ai_backend" and value not in ("", "site", "my_agent"):
            raise ValueError("AI 后端只能是 site 或 my_agent")
        if key == "ai_agent_kind" and value not in ("", "codex", "claude", "any"):
            raise ValueError("执行器类型只能是 codex / claude / any")
        if key == "createhub_beatreel_aspect" and value not in ("", "9:16", "16:9"):
            raise ValueError("Invalid aspect ratio")
        if key in ("ai_model", "pain_model") and value and value not in available:
            raise ValueError("Select a registered model")
        if value:
            clean[key] = value
    if partial:
        clean = {**{k: v for k, v in read(db, uid).items() if k not in data}, **clean}
    row = db.get(UserPreference, uid)
    if row is None:
        row = UserPreference(user_id=uid)
        db.add(row)
    row.preferences = json.dumps(clean, ensure_ascii=False)
    db.flush()
    return clean

def check_graph(db, uid, graph):
    owner = db.get(User, uid) if uid else None
    if owner is not None and owner.role == "admin" or uid is None:
        return
    if owner is None or not owner.is_active:
        raise ValueError("Pipeline owner is inactive")
    accounts = {(a.platform, a.key) for a in db.execute(
        select(SocialAccount).where(SocialAccount.owner_id == uid)).scalars()}
    for n in graph.get("nodes", []):
        kind, cfg = n["type"], n.get("config") or {}
        if kind not in MEMBER_NODES:
            raise ValueError("Members can use their own uploaded materials only")
        if kind == "generate.video":
            if cfg.get("beatreel_llm") or cfg.get("beatreel_image"):
                raise ValueError("成员使用管理员配置的出片模型")
            if cfg.get("write_model") and cfg["write_model"] not in set(models(db)):
                raise ValueError("请选择已登记的 InfoHub 写稿模型")
        if kind == "review.gate" and cfg.get("mode", "auto") != "manual":
            raise ValueError("Member pipelines require manual review")
        if kind == "publish.accounts":
            for platform, account in (cfg.get("targets") or {}).items():
                if account not in ("ai", "default") and (platform, account) not in accounts:
                    raise ValueError("Select one of your own accounts")


def publishing(db, conf, uid):
    prefs = read(db, uid)
    merged = {**conf, **prefs}
    merged["publish_min_gap_minutes"] = max(int(conf.get("publish_min_gap_minutes") or 0),
                                           int(prefs.get("publish_min_gap_minutes") or 0))
    global_cap = int(conf.get("publish_daily_cap") or 0)
    own_cap = prefs.get("publish_daily_cap")
    if own_cap is not None:
        merged["publish_daily_cap"] = min(global_cap, int(own_cap)) if global_cap else int(own_cap)
    return merged
