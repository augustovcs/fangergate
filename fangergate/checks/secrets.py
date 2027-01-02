"""Committed secrets, found by gitleaks."""

import json
from pathlib import Path

from fangergate.checks.scanner import run_scanner
from fangergate.domain.rule import Change, Rule, not_verifiable, violated
from fangergate.domain.run import Violation

SECRET = Rule("security.secret", "The pull request commits no secret, in any commit")
_CONFIG = str(Path(__file__).parent / "gitleaks.toml")
_COMMAND = [
    "gitleaks", "dir", "target", "--config", _CONFIG, "--ignore-gitleaks-allow",
    "--report-format", "json", "--report-path", "-", "--exit-code", "0",
    "--no-banner", "--log-level", "error",
]  # fmt: skip


def check(
    changes: list[Change], history: list[tuple[str, bytes | None]]
) -> list[Violation]:
    """`history` holds every version a commit of the pull request added."""
    found = []
    heads = []
    for change in changes:
        if change.file.change == "deleted":
            continue
        if change.unreadable:
            path = change.file.path
            found.append(not_verifiable(SECRET.id, path, change.unreadable))
        elif change.head:
            heads.append((change.file.path, change.head))
    for path, content in history:
        if content is None:
            why = "a version in an earlier commit is too large to read"
            found.append(not_verifiable(SECRET.id, path, why))
    # Final versions first: the same secret is reported where it still is.
    scanned = heads + [(path, content) for path, content in history if content]
    if not scanned:
        return found
    files = {f"{index}.txt": content for index, (_, content) in enumerate(scanned)}
    report = json.loads(run_scanner(_COMMAND, files) or "[]")

    before = [change.base for change in changes if change.base]
    seen = set()
    for leak in sorted(report, key=lambda leak: int(Path(leak["File"]).stem)):
        index = int(Path(leak["File"]).stem)
        path = scanned[index][0]
        key = (path, leak["RuleID"], leak["Secret"])
        # Already in the files before the change: not this pull request's.
        if key in seen or any(leak["Secret"].encode() in base for base in before):
            continue
        seen.add(key)
        where = "" if index < len(heads) else " in an earlier commit"
        line = leak["StartLine"] if not where else 0
        evidence = f"gitleaks rule {leak['RuleID']}{where} (value hidden)"
        found.append(violated(SECRET.id, path, line, evidence))
    return found
