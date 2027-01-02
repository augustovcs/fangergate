"""Run routes."""

from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, field_validator

from fangergate.service.github import parse_pr_url
from fangergate.service.runs import create_run, execute_run


class NewRun(BaseModel):
    pr_url: str
    ruleset: Literal["default"] = "default"

    @field_validator("pr_url")
    @classmethod
    def github_pull_request(cls, value: str) -> str:
        parse_pr_url(value)
        return value


def add_run_routes(router: APIRouter) -> None:
    @router.post("/runs", status_code=202)
    def post_run(body: NewRun, request: Request, tasks: BackgroundTasks) -> dict:
        store = request.app.state.store
        run = create_run(store, body.pr_url, body.ruleset)
        tasks.add_task(execute_run, store, run)
        return {"id": run.id, "status": run.status}

    @router.get("/runs/{run_id}")
    def get_run(run_id: str, request: Request) -> dict:
        run = request.app.state.store.get(run_id)
        if run is None:
            raise HTTPException(404, "Run not found")
        body = asdict(run) | {"verdict": None}
        del body["dedup_key"]
        return body
