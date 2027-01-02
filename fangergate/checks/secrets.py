"""Committed secrets, found by gitleaks."""

import json
from pathlib import Path

from fangergate.checks.scanner import run_scanner
from fangergate.domain.rule import Change, Rule, not_verifiable, violated
from fangergate.domain.run import Violation
from fangergate.domain.trace import Trace

SECRET = Rule("security.secret", "The pull request commits no secret, in any commit")
_CONFIG = str(Path(__file__).parent / "gitleaks.toml")
_COMMAND = [
    "gitleaks", "dir", "target", "--config", _CONFIG, "--ignore-gitleaks-allow",
    "--report-format", "json", "--report-path", "-", "--exit-code", "0",
    "--no-banner", "--log-level", "error",
]  # fmt: skip


def _scan(contents: list[bytes]) -> list[dict]:
    """gitleaks findings; "File" is "<index in contents>.txt"."""
    files = {f"{index}.txt": content for index, content in enumerate(contents)}
    return json.loads(run_scanner(_COMMAND, files) or "[]")


def find(contents: list[bytes]) -> set[str]:
    """The secrets gitleaks recognises in `contents`, for redaction."""
    return {leak["Secret"] for leak in _scan(contents)} if contents else set()


def check(
    changes: list[Change],
    history: list[tuple[str, bytes | None]],
    trace: Trace | None = None,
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
    # The old versions are scanned too: their lines are shown and must be redacted.
    before = [change.base for change in changes if change.base]
    everything = [content for _, content in scanned] + before
    if not everything:
        return found
    report = _scan(everything)
    if trace is not None:
        trace.secrets.update(leak["Secret"] for leak in report)
        for index, (path, content) in enumerate(scanned):
            what = f"the final content, {len(content.splitlines())} lines"
            if index >= len(heads):
                what = "a version from an earlier commit"
            trace.note(SECRET.id, path, f"gitleaks scanned {what}")

    seen = set()
    for leak in sorted(report, key=lambda leak: int(Path(leak["File"]).stem)):
        index = int(Path(leak["File"]).stem)
        if index >= len(scanned):
            continue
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
