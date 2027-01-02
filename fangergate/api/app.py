"""Application factory."""

import os

from fastapi import APIRouter, Depends, FastAPI

from fangergate.api.auth import require_token
from fangergate.api.errors import register_error_handlers


def api_router() -> APIRouter:
    """Router for /api/v1: every route added to it requires the token."""
    return APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])


def create_app() -> FastAPI:
    token = os.environ.get("FANGERGATE_API_TOKEN", "").strip()
    if not token:
        raise RuntimeError("FANGERGATE_API_TOKEN is not set")

    app = FastAPI(title="FangerGate")
    app.state.api_token = token
    register_error_handlers(app)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
