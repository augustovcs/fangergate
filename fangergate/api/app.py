"""Application factory."""

import os

from fastapi import APIRouter, Depends, FastAPI

from fangergate.api.auth import require_token
from fangergate.api.errors import register_error_handlers
from fangergate.api.notes import add_note_routes
from fangergate.api.panel import add_panel
from fangergate.api.runs import add_run_routes
from fangergate.api.webhooks import webhook_router
from fangergate.service.runs import now
from fangergate.service.store import RunStore


def api_router() -> APIRouter:
    """Router for /api/v1: every route added to it requires the token."""
    return APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])


def create_app() -> FastAPI:
    token = os.environ.get("FANGERGATE_API_TOKEN", "").strip()
    if not token:
        raise RuntimeError("FANGERGATE_API_TOKEN is not set")

    app = FastAPI(title="FangerGate")
    app.state.api_token = token
    app.state.webhook_secret = os.environ.get(
        "FANGERGATE_WEBHOOK_SECRET", ""
    ).strip()
    app.state.store = RunStore(
        os.environ.get("FANGERGATE_DB", "/data/fangergate.db")
    )
    # One process: anything unfinished at startup was cut off by a restart.
    app.state.store.fail_unfinished("interrupted by a restart", now())
    register_error_handlers(app)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    router = api_router()
    add_run_routes(router)
    add_note_routes(router)
    app.include_router(router)
    app.include_router(webhook_router())
    add_panel(app)
    return app
