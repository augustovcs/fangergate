"""Audit runs and their orchestration."""

import logging
import os
import sqlite3
import tempfile
import threading
import time
import traceback
import uuid
from dataclasses import asdict, replace
from datetime import UTC, datetime

from fangergate.checks import ruleset
from fangergate.domain.catalog import GATE
from fangergate.domain.run import Run, Status
from fangergate.domain.trace import Trace
from fangergate.service import github, ledger, llm, views, workspace
from fangergate.service.context import RepoTools, build_context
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


def execute_run(store: RunStore, run: Run, force: bool = False) -> None:
    """`force` calls the model again instead of reusing stored answers."""
    with _slots, tempfile.TemporaryDirectory() as directory:
        _execute(store, run, directory, force)


def _execute(store: RunStore, run: Run, directory: str, force: bool) -> None:
    run = replace(run, status=Status.RUNNING)
    store.save(run)
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    trace = Trace()
    files: list[tuple] = []
    clock = [time.monotonic()]
    doing = ["Fetch the pull request"]

    def done(outcome: str = "done", then: str = "") -> None:
        previous, clock[0] = clock[0], time.monotonic()
        ms = round((clock[0] - previous) * 1000)
        trace.steps.append({"name": doing[0], "outcome": outcome, "ms": ms})
        doing[0] = then

    try:
        owner, repo, number = github.parse_pr_url(run.pr_url)
        base, head = run.base_sha, run.head_sha
        if head is None:  # a webhook run already knows its commits
            base, head = github.fetch_pr_commits(owner, repo, number, token)
            run = replace(run, base_sha=base, head_sha=head)
        url = f"https://github.com/{owner}/{repo}.git"
        changes, history, paths = workspace.read_changes(
            url, number, base, head, token, lambda: done(then="Read the changed files"),
            directory=directory,
        )  # fmt: skip
        done(f"{len(changes)} files", "Run the rules")
        violations, skipped = ruleset.evaluate(
            f"{owner}/{repo}", changes, history, paths, trace
        )
        clock[0] = time.monotonic()
        doing[0] = "Semantic check"
        ledger.bind(run.id, f"{owner}/{repo}#{number}")
        review = llm.check(
            changes,
            lambda: github.fetch_pr_text(owner, repo, number, token),
            head,
            trace.secrets,
            build=lambda description, commits: (
                build_context(
                    directory, base, head, description, commits,
                    store.get_notes(f"{owner}/{repo}"),
                ),
                RepoTools(directory, base, head),
            ),
            read=lambda path: workspace.read_file(directory, token, head, path),
            force=force,
        )
        if review.disabled:
            skipped = [*skipped, llm.CHECK]
        done(review.outcome, "Result")
        if not review.disabled:
            trace.steps[-1] |= {"passes": review.passes, "omitted": review.omitted}
        violations = [
            replace(v, evidence=views.redact(v.evidence, trace.secrets))
            for v in [*violations, *review.violations]
        ]
        files = views.file_views(changes, violations, trace, ruleset.RULES, skipped)
        result = "failed" if any(v.severity >= GATE for v in violations) else "passed"
        done(result)
        run = replace(
            run,
            status=Status.DONE,
            files=[file for file, _ in files],
            violations=violations,
            skipped_rules=skipped,
            result=result,
            model=review.model,
            prompt_version=review.prompt_version,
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
        run = replace(run, result="error")
        done("failed")
    run = replace(run, finished_at=now(), steps=trace.steps)
    store.save_files(run.id, [data for _, data in files])
    store.save(run)
    publish_status(run)
