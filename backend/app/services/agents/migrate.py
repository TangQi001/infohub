"""一次性迁移（M4 收尾，2026-10-10）：老的 ai_base_url / ai_api_key / ai_model / pain_model 设置 → 「AI 供应商」。

原来摘要、痛点打分、AI 挑选、写文章共用一组单独的地址和 key（设置 → AI 通路），模型名不带供应商。
现在模型一律写成「供应商名/模型名」，地址和 key 只在 ai_providers 里。迁移规则：

- 已有供应商的地址和 key 都和老设置一样（chat 接口）→ 就用它；
- 否则新建一个叫 `ai-default` 的供应商装老地址和 key；
- ai_model、pain_model 没带「/」的，前面补上这个供应商名。

API 启动时跑（设置标记 ai_settings_migrated 守着，只跑一次）。老设置的行留在 app_settings 里不删，出问题能看。
"""
from __future__ import annotations

import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings as env
from ...models import AIProvider, AppSetting
from .. import runtime_settings
from ..secret_values import reveal

log = logging.getLogger(__name__)
FLAG = "ai_settings_migrated"


def _raw(db: Session, key: str, default: str = "") -> str:
    row = db.get(AppSetting, key)
    return reveal(row.value) if row is not None and row.value is not None else default


def migrate_legacy_settings(db: Session) -> str | None:
    """返回用的供应商名；已经迁过返回 None。调用方提交。"""
    conf = runtime_settings.load(db, fresh=True)
    if conf.get(FLAG):
        return None
    base = (_raw(db, "ai_base_url", env.ai_base_url) or "").strip().rstrip("/")
    key = (_raw(db, "ai_api_key", env.ai_api_key) or "").strip()
    name = ""
    if base:
        for p in db.execute(select(AIProvider).order_by(AIProvider.id)).scalars():
            if p.base_url.rstrip("/") == base and p.api_style == "chat" and (not key or p.api_key == key):
                name = p.name
                break
        if not name and key:
            name = "ai-default"
            if db.execute(select(AIProvider).where(AIProvider.name == name)).scalar_one_or_none() is None:
                db.add(AIProvider(name=name, base_url=base, api_key=key, api_style="chat",
                                  models=json.dumps([], ensure_ascii=False), note="从老的「AI 通路」设置迁过来的"))
                db.flush()
    updates: dict[str, object] = {FLAG: True}
    for k in ("ai_model", "pain_model"):
        v = (_raw(db, k, env.ai_model if k == "ai_model" else "") or "").strip()
        if v and "/" not in v and name:
            updates[k] = f"{name}/{v}"
            # 下拉选项来自供应商的模型列表：把这个模型名补进去，免得设置页上显示成空。
            p = db.execute(select(AIProvider).where(AIProvider.name == name)).scalar_one()
            models = json.loads(p.models or "[]")
            if v not in models:
                p.models = json.dumps(models + [v], ensure_ascii=False)
    # 老默认模型 gpt-4o-mini 是代码里的出厂值，nai 网关上没有渠道（一直不通，所以摘要一直关着）。
    # 有一个能用的打分模型时，默认模型就跟它走，免得迁完以后默认模型还是个调不通的名字。
    ai_spec = str(updates.get("ai_model") or "")
    if ai_spec.endswith("/gpt-4o-mini") and updates.get("pain_model"):
        updates["ai_model"] = updates["pain_model"]
    runtime_settings.save(db, updates)
    log.info("AI settings migrated to provider %r: %s", name or "(none)", {k: v for k, v in updates.items() if k != FLAG})
    return name or ""
