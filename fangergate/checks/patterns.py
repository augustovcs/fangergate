"""Insecure patterns, found by Semgrep with the rules next to this file."""

import json
import subprocess
from collections import Counter
from pathlib import Path, PurePosixPath

from fangergate.checks.scanner import run_scanner
from fangergate.domain.rule import Change, Rule, not_verifiable, violated
from fangergate.domain.run import Violation
from fangergate.domain.trace import Trace

INSECURE = Rule("security.insecure-pattern", "The change adds no insecure pattern")

_LANGUAGES = {
    ".py": "python", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js",
    ".ts": "ts", ".tsx": "ts",
}  # fmt: skip
_COMMAND = [
    "semgrep", "scan", "--config", str(Path(__file__).parent / "semgrep.yml"),
    "--metrics=off", "--disable-version-check", "--disable-nosem", "--no-git-ignore",
    "--max-target-bytes=0", "--json", "--quiet", "target",
]  # fmt: skip


def check(changes: list[Change], trace: Trace | None = None) -> list[Violation]:
    found = []
    targets: list[Change] = []
    for change in changes:
        path = change.file.path
        suffix = PurePosixPath(path).suffix.lower()
        if change.file.change == "deleted" or suffix not in _LANGUAGES:
            continue
        if change.unreadable:
            found.append(not_verifiable(INSECURE.id, path, change.unreadable))
        elif change.head:
            targets.append(change)
    if not targets:
        return found

    contents = {}
    for index, change in enumerate(targets):
        suffix = PurePosixPath(change.file.path).suffix.lower()
        contents[f"head{index}{suffix}"] = change.head
        if change.base:
            contents[f"base{index}{suffix}"] = change.base
    report = json.loads(run_scanner(_COMMAND, contents))

    scanned = {Path(path).name for path in report["paths"]["scanned"]}
    failed = set()
    for error in report["errors"]:
        if not error.get("path"):
            raise RuntimeError("semgrep could not run its rules")
        failed.add(Path(error["path"]).name)

    # Matches by file and text: what the base already had is not new.
    existing: Counter = Counter()
    added = []
    for result in sorted(report["results"], key=lambda r: r["start"]["line"]):
        name = Path(result["path"]).name
        lines = contents[name].splitlines()
        text = b"\n".join(lines[result["start"]["line"] - 1 : result["end"]["line"]])
        index = int(PurePosixPath(name).stem[4:])
        rule = result["check_id"].rsplit(".", 1)[-1]
        key = (index, rule, text.strip())
        if name.startswith("base"):
            existing[key] += 1
        else:
            added.append((key, result))

    for key, result in added:
        index, rule, _ = key
        if existing[key]:
            existing[key] -= 1
            continue
        evidence = f"semgrep {rule}: {result['extra']['message']}"
        path = targets[index].file.path
        found.append(violated(INSECURE.id, path, result["start"]["line"], evidence))

    for index, change in enumerate(targets):
        name = f"head{index}{PurePosixPath(change.file.path).suffix.lower()}"
        analysed = name not in failed and name in scanned
        if analysed and _parses(name, change.head):
            if trace is not None:
                what = f"Semgrep analysed the whole file, {len(change.head.splitlines())} lines"
                if change.base:
                    what += ", and reported only what the old version did not have"
                trace.note(INSECURE.id, change.file.path, what)
        else:
            why = "semgrep could not analyse the whole file"
            found.append(not_verifiable(INSECURE.id, change.file.path, why))
    return found


def _parses(name: str, content: bytes) -> bool:
    """A scan skips what it cannot parse without saying so; ask the parser."""
    language = _LANGUAGES[PurePosixPath(name).suffix]
    command = ["semgrep", "show", "dump-ast", language, f"target/{name}"]
    try:
        run_scanner(command, {name: content}, output=False)
    except subprocess.CalledProcessError as error:
        if error.returncode == 3:  # syntax error
            return False
        raise
    return True
