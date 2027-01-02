"""Runs in SQLite."""

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from fangergate.domain.run import ChangedFile, Run, Status, Violation

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id          TEXT PRIMARY KEY,
  pr_url      TEXT NOT NULL,
  ruleset     TEXT NOT NULL,
  status      TEXT NOT NULL,
  base_sha    TEXT,
  head_sha    TEXT,
  files       TEXT,
  error       TEXT,
  created_at  TEXT NOT NULL,
  finished_at TEXT
)
"""

# Columns added after the first release: older volumes get them on startup.
_ADDED = (
    "dedup_key", "result", "violations", "skipped_rules", "steps",
    "model", "prompt_version",
)  # fmt: skip

# One row per changed file: what its page shows, already redacted.
_FILES = """
CREATE TABLE IF NOT EXISTS run_files (
  id     TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  data   TEXT NOT NULL
)
"""

# What the user wants the review to know about a repository ("owner/repo").
_NOTES = "CREATE TABLE IF NOT EXISTS repo_notes (repo TEXT PRIMARY KEY, notes TEXT NOT NULL)"

# A run that errored was not audited, so the same head may be tried again.
_DEDUP = (
    "CREATE UNIQUE INDEX IF NOT EXISTS runs_dedup ON runs (dedup_key)"
    " WHERE status <> 'error'"
)


class RunStore:
    # One connection per call: requests and background work use different threads.
    def __init__(self, path: str, read_only: bool = False):
        self.path = path
        self._uri = Path(path).absolute().as_uri() + ("?mode=ro" if read_only else "")
        if read_only:
            return  # nothing is created or migrated: the API does that
        # Readers never wait for the writer; the mode is kept in the file.
        self._execute("PRAGMA journal_mode = WAL")
        self._execute(_SCHEMA)
        existing = {row["name"] for row in self._execute("PRAGMA table_info(runs)")}
        if "verdict" in existing and "result" not in existing:
            self._rename_verdict()
            existing = existing - {"verdict"} | {"result"}
        for column in _ADDED:
            if column not in existing:
                self._execute(f"ALTER TABLE runs ADD COLUMN {column} TEXT")
        self._execute(_DEDUP)
        self._execute(_FILES)
        self._execute(_NOTES)

    def get_notes(self, repo: str) -> str:
        rows = self._execute("SELECT notes FROM repo_notes WHERE repo = ?", (repo.lower(),))
        return rows[0]["notes"] if rows else ""

    def set_notes(self, repo: str, notes: str) -> None:
        self._execute(
            "INSERT INTO repo_notes VALUES (?, ?)"
            " ON CONFLICT (repo) DO UPDATE SET notes = excluded.notes",
            (repo.lower(), notes),
        )

    def _execute(self, sql: str, values: tuple | dict = ()) -> list[sqlite3.Row]:
        with closing(sqlite3.connect(self._uri, uri=True)) as connection, connection:
            connection.row_factory = sqlite3.Row
            return connection.execute(sql, values).fetchall()

    def _rename_verdict(self) -> None:
        """"verdict" (pass, fail) became "result" (passed, failed)."""
        columns = {row["name"] for row in self._execute("PRAGMA table_info(runs)")}
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN")
            connection.execute("ALTER TABLE runs RENAME COLUMN verdict TO result")
            connection.execute(
                "UPDATE runs SET result = CASE result WHEN 'pass' THEN 'passed'"
                " WHEN 'fail' THEN 'failed' ELSE result END"
            )
            if "steps" not in columns:
                return
            for old, new in (("pass", "passed"), ("fail", "failed"), ("failed", "failed")):
                connection.execute(
                    "UPDATE runs SET steps = replace(steps, ?, ?)",
                    (
                        f'"name": "Verdict", "outcome": "{old}"',
                        f'"name": "Result", "outcome": "{new}"',
                    ),
                )

    def save(self, run: Run) -> None:
        row = asdict(run)
        for name in ("files", "violations", "skipped_rules", "steps"):
            row[name] = json.dumps(row[name])
        columns = ", ".join(row)
        placeholders = ", ".join(f":{name}" for name in row)
        updates = ", ".join(f"{name} = excluded.{name}" for name in row)
        # Not OR REPLACE: that would delete the other row of a duplicated head.
        self._execute(
            f"INSERT INTO runs ({columns}) VALUES ({placeholders})"
            f" ON CONFLICT (id) DO UPDATE SET {updates}",
            row,
        )

    def save_files(self, run_id: str, files: list[dict]) -> None:
        for data in files:
            self._execute(
                "INSERT INTO run_files (id, run_id, data) VALUES (?, ?, ?)",
                (data["id"], run_id, json.dumps(data)),
            )

    def get_file(self, file_id: str) -> dict | None:
        rows = self._execute(
            "SELECT run_id, data FROM run_files WHERE id = ?", (file_id,)
        )
        if not rows:
            return None
        return json.loads(rows[0]["data"]) | {"run_id": rows[0]["run_id"]}

    def latest(self, limit: int = 100) -> list[dict]:
        rows = self._execute(
            "SELECT id, pr_url, status, result, created_at FROM runs"
            " ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in rows]

    def find_audit(self, dedup_key: str) -> Run | None:
        rows = self._execute(
            "SELECT id FROM runs WHERE dedup_key = ? AND status <> 'error'",
            (dedup_key,),
        )
        return self.get(rows[0]["id"]) if rows else None

    def fail_unfinished(self, error: str, finished_at: str) -> None:
        self._execute(
            "UPDATE runs SET status = ?, error = ?, finished_at = ?, result = 'error'"
            " WHERE status IN (?, ?)",
            (Status.ERROR, error, finished_at, Status.QUEUED, Status.RUNNING),
        )

    def get(self, run_id: str) -> Run | None:
        rows = self._execute("SELECT * FROM runs WHERE id = ?", (run_id,))
        if not rows:
            return None
        row = dict(rows[0])
        row["status"] = Status(row["status"])
        row["files"] = [ChangedFile(**f) for f in json.loads(row["files"] or "[]")]
        row["violations"] = [
            Violation(**v) for v in json.loads(row["violations"] or "[]")
        ]
        row["skipped_rules"] = json.loads(row["skipped_rules"] or "[]")
        row["steps"] = json.loads(row["steps"] or "[]")
        return Run(**row)
