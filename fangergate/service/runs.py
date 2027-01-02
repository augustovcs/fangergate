"""Audit runs and their orchestration."""

import logging
import os
import sqlite3
import threading
import traceback
import uuid
from dataclasses import asdict, replace
from datetime import UTC, datetime

from fangergate.checks import ruleset
from fangergate.domain.run import Run, Status
from fangergate.service import github, workspace
from fangergate.service.status import publish_status
from fangergate.service.store import RunStore


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_rules() -> list[dict]:
    return [asdict(rule) for rule in ruleset.RULES]


def create_run(store: RunStore, pr_url: str, ruleset: str) -> Run:
    run = Run(uuid.uuid4().hex, pr_url, ruleset, Status.QUEUED, now())
    store.save(run)
    return run


def create_webhook_run(
    store: RunStore, pr_url: str, base_sha: str, head_sha: str
) -> tuple[Run, bool]:
    """Return (run, created): the existing run when this head was already taken."""
    owner, repo, number = github.parse_pr_url(pr_url)
    key = f"{owner}/{repo}#{number}@{head_sha}".lower()
    run = Run(
        uuid.uuid4().hex, pr_url, "default", Status.QUEUED, now(),
        base_sha=base_sha, head_sha=head_sha, dedup_key=key,
    )  # fmt: skip
    try:
        store.save(run)
    except sqlite3.IntegrityError:
        return store.find_audit(key), False
    return run, True


# shortcut: a burst of webhooks waits here holding threads; use a real queue
# when the volume asks for one.
_slots = threading.Semaphore(2)


def execute_run(store: RunStore, run: Run) -> None:
    with _slots:
        _execute(store, run)


def _execute(store: RunStore, run: Run) -> None:
    run = replace(run, status=Status.RUNNING)
    store.save(run)
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    try:
        owner, repo, number = github.parse_pr_url(run.pr_url)
        base, head = run.base_sha, run.head_sha
        if head is None:  # a webhook run already knows its commits
            base, head = github.fetch_pr_commits(owner, repo, number, token)
            run = replace(run, base_sha=base, head_sha=head)
        url = f"https://github.com/{owner}/{repo}.git"
        changes, history, paths = workspace.read_changes(
            url, number, base, head, token
        )
        violations, skipped = ruleset.evaluate(
            f"{owner}/{repo}", changes, history, paths
        )
        run = replace(
            run,
            status=Status.DONE,
            files=[change.file for change in changes],
            violations=violations,
            skipped_rules=skipped,
            verdict="fail" if violations else "pass",
        )
    except github.RunError as error:
        run = replace(run, status=Status.ERROR, error=str(error))
    except Exception as error:
        # No exception message: it may quote content of the audited repository.
        logging.getLogger(__name__).error(
            "run %s failed: %s\n%s",
            run.id,
            type(error).__name__,
            "".join(traceback.format_tb(error.__traceback__)),
        )
        run = replace(run, status=Status.ERROR, error="internal error")
    if run.status == Status.ERROR:
        run = replace(run, verdict="error")
    run = replace(run, finished_at=now())
    store.save(run)
    publish_status(run)
