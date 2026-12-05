from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.routes import backfill_folders, retire_legacy_radar, router
from .api.workbench import router as workbench_router
from .api.pipelines import router as pipelines_router
from .api.archive import router as archive_router
from .api.accounts import router as accounts_router
from .api.articles import router as articles_router
from .api.auth import require_access, router as auth_router
from .api.ai import router as ai_router
from .api.automations import router as automations_router
from .api.integrations import router as integrations_router
from .api.github_issues import router as github_issues_router
from .api.app_update import router as app_update_router
from .api.channel_modules import router as channel_modules_router
from .api.buddy import router as buddy_router
from .api.demand_radar import router as demand_radar_router
from .api.desk import router as desk_router
from .api.modules import router as modules_router
from .api.publish import router as publish_router
from .api.preferences import router as preferences_router
from .api.storyboards import router as storyboards_router
from .api.publishhub import router as publishhub_router
from .api.tool_topics import router as tool_topics_router
from .api.catalog import router as catalog_router
from .api.mcp import router as mcp_router
from .api.agent import router as agent_router
from .api.billing import router as billing_router
from .db import init_db, session_scope
from .seed import seed_default_feeds
from .services.agents.migrate import migrate_legacy_settings
from .services.auth import bootstrap_admin
from .services import tenancy

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with session_scope() as db:
        seed_default_feeds(db)
        # Groups that only ever existed as strings on feeds get real rows, so an
        # upgraded deployment can reorder the groups it already has.
        backfill_folders(db)
        retire_legacy_radar(db)
        bootstrap_admin(db)
        # M4 收尾（2026-10-10）：老的「AI 通路」地址和 key 迁成一家 AI 供应商，模型改写成「供应商/模型」。只跑一次。
        migrate_legacy_settings(db)
    with session_scope() as db:
        # 多用户（2026-12-05）：单人时代的订阅、分组、模块、已读/收藏全部挂到主管理员名下。只跑一次。
        tenancy.migrate(db)
    yield


app = FastAPI(title="InfoHub", version="0.1.0", lifespan=lifespan)

# The UI is served same-origin by nginx in the shipped compose file, so CORS is
# only needed when someone runs the Vite dev server against this API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    # The session lives in a cookie (services/auth.py); the dev server is cross-origin.
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Login, logout, user admin: each route declares its own check.
app.include_router(auth_router, prefix="/api")
# Everything else: logged-in admin or runner token; other users reach only
# services/auth.USER_ROUTES, plus CREATOR_ROUTES with an active membership (default deny).
for _router in (
    router, workbench_router, pipelines_router, archive_router, accounts_router, articles_router, ai_router, desk_router,
    modules_router, publish_router, publishhub_router, preferences_router, storyboards_router, buddy_router, demand_radar_router,
    tool_topics_router, automations_router, integrations_router, github_issues_router, app_update_router,
    channel_modules_router, catalog_router, mcp_router, agent_router, billing_router,
):
    app.include_router(_router, prefix="/api", dependencies=[Depends(require_access)])


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
