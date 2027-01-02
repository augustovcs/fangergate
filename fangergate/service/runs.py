"""Audit runs and their orchestration."""

import logging
import os
import uuid
from dataclasses import replace
from datetime import UTC, datetime

from fangergate.domain.run import Run, Status
from fangergate.service import github, workspace
from fangergate.service.store import RunStore


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def create_run(store: RunStore, pr_url: str, ruleset: str) -> Run:
    run = Run(uuid.uuid4().hex, pr_url, ruleset, Status.QUEUED, now())
    store.save(run)
    return run


def execute_run(store: RunStore, run: Run) -> None:
    run = replace(run, status=Status.RUNNING)
    store.save(run)
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    try:
        owner, repo, number = github.parse_pr_url(run.pr_url)
        base, head = github.fetch_pr_commits(owner, repo, number, token)
        run = replace(run, base_sha=base, head_sha=head)
        url = f"https://github.com/{owner}/{repo}.git"
        files = workspace.changed_files(url, number, base, head, token)
        run = replace(run, status=Status.DONE, files=files)
    except github.RunError as error:
        run = replace(run, status=Status.ERROR, error=str(error))
    except Exception:
        logging.getLogger(__name__).exception("run %s failed", run.id)
        run = replace(run, status=Status.ERROR, error="internal error")
    store.save(replace(run, finished_at=now()))
