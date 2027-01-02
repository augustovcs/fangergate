"""GitHub webhook: new pull requests enter by themselves."""

import hashlib
import hmac
import json
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StringConstraints, ValidationError

from fangergate.service.runs import create_webhook_run, execute_run

MAX_BODY = 1024 * 1024
_ACTIONS = {"opened", "synchronize", "reopened", "ready_for_review"}
Sha = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class _Commit(BaseModel):
    sha: Sha


class _PullRequest(BaseModel):
    draft: bool = False
    base: _Commit
    head: _Commit


class _Repository(BaseModel):
    full_name: str


class _Event(BaseModel):
    number: int
    pull_request: _PullRequest
    repository: _Repository


async def _signed_body(request: Request, secret: str) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise HTTPException(413, "Body too large")
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    given = request.headers.get("X-Hub-Signature-256", "")
    if not hmac.compare_digest(expected.encode(), given.encode()):
        raise HTTPException(401, "Missing or invalid signature")
    return bytes(body)


def _ignored(reason: str) -> JSONResponse:
    return JSONResponse({"ignored": reason})


def webhook_router() -> APIRouter:
    router = APIRouter()

    @router.post("/webhooks/github", status_code=202)
    async def github_webhook(request: Request, tasks: BackgroundTasks):
        secret = request.app.state.webhook_secret
        if not secret:
            raise HTTPException(404, "Not Found")
        body = await _signed_body(request, secret)
        if request.headers.get("X-GitHub-Event") != "pull_request":
            return _ignored("event")
        try:
            payload = json.loads(body)
            if payload.get("action") not in _ACTIONS:
                return _ignored("action")
            event = _Event.model_validate(payload)
            url = f"https://github.com/{event.repository.full_name}/pull/{event.number}"
            if event.pull_request.draft:
                return _ignored("draft")
            store = request.app.state.store
            run, created = create_webhook_run(
                store, url, event.pull_request.base.sha, event.pull_request.head.sha
            )
        except (ValueError, AttributeError, ValidationError) as error:
            raise HTTPException(422, "Not a pull_request payload") from error
        if not created:
            return JSONResponse({"id": run.id, "duplicate": True})
        tasks.add_task(execute_run, store, run)
        return {"id": run.id, "status": run.status}

    return router
