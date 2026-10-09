from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .api.routes import backfill_folders, router
from .api.workbench import router as workbench_router
from .api.pipelines import router as pipelines_router
from .api.archive import router as archive_router
from .api.accounts import router as accounts_router
from .api.articles import router as articles_router
from .config import settings
from .db import init_db, session_scope
from .seed import seed_default_feeds

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")


def require_token(authorization: str | None = Header(default=None)) -> None:
    """Optional single-user gate.

    With INFOHUB_AUTH_TOKEN unset the API is open, which is the right default
    for something running behind a VPN or on a home LAN. Set it before exposing
    the port to the internet.
    """
    if not settings.auth_token:
        return
    expected = f"Bearer {settings.auth_token}"
    if authorization != expected:
        raise HTTPException(401, "invalid or missing token")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with session_scope() as db:
        seed_default_feeds(db)
        # Groups that only ever existed as strings on feeds get real rows, so an
        # upgraded deployment can reorder the groups it already has.
        backfill_folders(db)
    yield


app = FastAPI(title="InfoHub", version="0.1.0", lifespan=lifespan)

# The UI is served same-origin by nginx in the shipped compose file, so CORS is
# only needed when someone runs the Vite dev server against this API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api", dependencies=[Depends(require_token)])
app.include_router(workbench_router, prefix="/api", dependencies=[Depends(require_token)])
app.include_router(pipelines_router, prefix="/api", dependencies=[Depends(require_token)])
app.include_router(archive_router, prefix="/api", dependencies=[Depends(require_token)])
app.include_router(accounts_router, prefix="/api", dependencies=[Depends(require_token)])
app.include_router(articles_router, prefix="/api", dependencies=[Depends(require_token)])


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
