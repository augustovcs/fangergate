"""What the panel shows of each changed file, built while its content is at hand.

The clone is deleted after the run, so this is stored. It is redacted first and
capped: nothing here goes to the database with a secret gitleaks recognised.
"""

import difflib
import uuid
from dataclasses import asdict, replace

from fangergate.domain.rule import Change, Rule
from fangergate.domain.run import ChangedFile, Violation
from fangergate.domain.trace import Trace

CONTEXT = 3
MAX_LINES = 20_000  # per side, above that no diff is computed
MAX_ROWS = 2_000  # per file
MAX_LINE = 500  # characters
MAX_RUN = 2_000_000  # characters of code per run
HIDDEN = "[line hidden: it holds a secret]"


def _needles(secrets: set[str]) -> list[str]:
    """Each line of each secret: a private key spans many."""
    return [line.strip() for value in secrets for line in value.splitlines() if line.strip()]


def redact(text: str, secrets: set[str]) -> str:
    for needle in _needles(secrets):
        text = text.replace(needle, "[hidden]")
    return text


def _lines(content: bytes | None) -> list[str]:
    return [] if content is None else content.decode(errors="replace").splitlines()


def diff(change: Change, findings: list[Violation], secrets: set[str]) -> dict:
    """Rows of [kind, old line, new line, text]; kind is ' ', '+', '-' or '@' (gap)."""
    if change.unreadable:
        return {"rows": [], "truncated": False, "note": f"Not shown: {change.unreadable}."}
    if b"\0" in (change.base or b"") or b"\0" in (change.head or b""):
        return {"rows": [], "truncated": False, "note": "Not shown: binary file."}
    old, new = _lines(change.base), _lines(change.head)
    if max(len(old), len(new)) > MAX_LINES:
        return {"rows": [], "truncated": True, "note": f"Not shown: over {MAX_LINES} lines."}

    rows = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=len(old) + len(new) > 4000)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            rows += [(" ", i1 + k + 1, j1 + k + 1, old[i1 + k]) for k in range(i2 - i1)]
            continue
        rows += [("-", i + 1, None, old[i]) for i in range(i1, i2)]
        rows += [("+", None, j + 1, new[j]) for j in range(j1, j2)]

    marked = {(v.side, v.line) for v in findings if v.line}
    found = [i for i, (_, o, n, _) in enumerate(rows) if ("old", o) in marked or ("new", n) in marked]
    changed = [i for i, row in enumerate(rows) if row[0] != " "]
    # The lines with findings first, so the cap never cuts them.
    keep: set[int] = set()
    truncated = False
    for index in found + changed:
        around = set(range(max(0, index - CONTEXT), min(len(rows), index + CONTEXT + 1))) - keep
        if len(keep) + len(around) > MAX_ROWS:
            truncated = True
            break
        keep |= around

    needles = _needles(secrets)
    shown, previous = [], -1
    for index in sorted(keep):
        if index != previous + 1:
            shown.append(["@", None, None, ""])
        previous = index
        kind, old_line, new_line, text = rows[index]
        if any(needle in text for needle in needles):
            text = HIDDEN
        elif len(text) > MAX_LINE:
            text, truncated = text[:MAX_LINE] + " [cut]", True
        shown.append([kind, old_line, new_line, text])
    note = "" if rows else "Empty file or no content."
    if rows and not keep:
        note = "No line changed."
    return {"rows": shown, "truncated": truncated, "note": note}


def _outcome(found: list[Violation], examined: list[str]) -> str:
    reasons = {v.reason for v in found}
    for reason in ("violated", "not_verifiable"):
        if reason in reasons:
            return reason
    return "passed" if examined else "not_applicable"


def file_views(
    changes: list[Change],
    violations: list[Violation],
    trace: Trace,
    rules: tuple[Rule, ...],
    skipped: list[str],
) -> list[tuple[ChangedFile, dict]]:
    """Each changed file with its random id and what is stored about it."""
    views, used = [], 0
    for change in changes:
        path = change.file.path
        findings = [v for v in violations if v.file == path]
        shown = diff(change, findings, trace.secrets)
        size = sum(len(row[3]) for row in shown["rows"])
        if used + size > MAX_RUN:
            shown = {"rows": [], "truncated": True, "note": "Not stored: the run's size limit was reached."}
        else:
            used += size
        outcomes = []
        for rule in rules:
            examined = [redact(t, trace.secrets) for t in trace.notes.get((rule.id, path), [])]
            if rule.id in skipped:
                examined = []
            outcomes.append(
                {
                    "id": rule.id,
                    "description": rule.description,
                    "outcome": _outcome([v for v in findings if v.rule_id == rule.id], examined),
                    "examined": examined,
                }
            )
        file = replace(change.file, id=str(uuid.uuid4()))
        data = asdict(file) | {
            "diff": shown,
            "rules": outcomes,
            "findings": [asdict(v) for v in findings],
        }
        views.append((file, data))
    return views
