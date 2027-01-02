"""An audit run."""

from dataclasses import dataclass, field
from enum import StrEnum


class Status(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"


@dataclass(frozen=True)
class ChangedFile:
    path: str
    change: str  # added | modified | deleted | renamed
    old_path: str | None = None
    id: str | None = None  # random, set when stored; runs of old versions have none


@dataclass(frozen=True)
class Violation:
    rule_id: str
    file: str
    line: int  # 0 when no line applies
    reason: str  # violated | not_verifiable
    evidence: str
    side: str = "new"  # the version `line` counts in: old or new


@dataclass(frozen=True)
class Run:
    id: str
    pr_url: str
    ruleset: str
    status: Status
    created_at: str
    base_sha: str | None = None
    head_sha: str | None = None
    files: list[ChangedFile] = field(default_factory=list)
    error: str | None = None
    finished_at: str | None = None
    # Set on webhook runs: one audit per repository, pull request and head.
    dedup_key: str | None = None
    verdict: str | None = None  # pass | fail | error, set when the run ends
    violations: list[Violation] = field(default_factory=list)
    skipped_rules: list[str] = field(default_factory=list)  # not applicable here
    steps: list[dict] = field(default_factory=list)  # what happened, in order
