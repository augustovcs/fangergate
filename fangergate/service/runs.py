"""Audit runs and their orchestration."""

import uuid
from datetime import UTC, datetime

from fangergate.domain.run import Run, Status
from fangergate.service.store import RunStore


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def create_run(store: RunStore, pr_url: str, ruleset: str) -> Run:
    run = Run(uuid.uuid4().hex, pr_url, ruleset, Status.QUEUED, now())
    store.save(run)
    return run
