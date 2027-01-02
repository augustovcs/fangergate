"""Run routes."""

from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, field_validator

from fangergate.domain.catalog import source_of
from fangergate.domain.run import Run
from fangergate.service import ledger
from fangergate.service.github import parse_pr_url
from fangergate.service.runs import create_run, default_rules, execute_run


class NewRun(BaseModel):
    pr_url: str
    ruleset: Literal["default"] = "default"
    force: bool = False  # call the model again, ignoring stored answers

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
        tasks.add_task(execute_run, store, run, body.force)
        return {"id": run.id, "status": run.status}

    def find(run_id: str, request: Request) -> Run:
        run = request.app.state.store.get(run_id)
        if run is None:
            raise HTTPException(404, "Run not found")
        return run

    # shortcut: only the latest 100, paginate when older runs must be reached.
    @router.get("/runs")
    def list_runs(request: Request) -> dict:
        return {"runs": request.app.state.store.latest()}

    @router.get("/runs/{run_id}")
    def get_run(run_id: str, request: Request) -> dict:
        body = asdict(find(run_id, request))
        del body["dedup_key"], body["violations"]
        body["cost_usd"] = ledger.run_cost(run_id)
        body["llm_calls"] = ledger.run_calls(run_id)
        return body

    @router.get("/runs/{run_id}/violations")
    def get_violations(run_id: str, request: Request) -> dict:
        run = find(run_id, request)
        # A null result means not audited yet: an empty list is not a pass.
        found = [asdict(v) | {"source": source_of(v.rule_id)} for v in run.violations]
        return {"result": run.result, "violations": found}

    @router.get("/files/{file_id}")
    def get_file(file_id: str, request: Request) -> dict:
        data = request.app.state.store.get_file(file_id)
        if data is None:
            raise HTTPException(404, "File not found")
        for finding in data["findings"]:
            finding["source"] = source_of(finding["rule_id"])
        return data

    @router.get("/spend")
    def get_spend() -> dict:
        return {"providers": ledger.spend()}

    @router.get("/rules")
    def get_rules() -> dict:
        return {"ruleset": "default", "rules": default_rules()}
