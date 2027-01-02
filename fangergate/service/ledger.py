"""Every paid model call: recorded in full, and refused when a cap could be passed.

Anything that calls a paid model (the review passes, embeddings) goes through this:

    with ledger.call(model, role, request, max_output=0) as entry:
        answer = ...  # the API call
        entry.done(input_tokens, output_tokens, response)

`request` and `response` must already be redacted. The run and pull request come
from `ledger.bind`, set by the run flow in the same thread. The worst-case cost
is reserved before the call, in the same transaction that checks the caps, so
parallel runs cannot pass them together.
"""

import os
import sqlite3
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime

MAX_PER_PR = 0.50  # USD, over every run of the pull request
MAX_PER_DAY = 3.0  # UTC day
MAX_TOTAL = 80.0

# Each provider has its own prices and its own caps: its spend is counted apart.
# USD per million tokens (input, output).
PRICES = {
    "bedrock": {  # us-east-2, `us.` inference profiles
        "us.anthropic.claude-sonnet-4-6": (3.30, 16.50),
        "us.anthropic.claude-haiku-4-5-20251001-v1:0": (1.10, 5.50),
        "us.amazon.nova-2-lite-v1:0": (0.33, 2.75),
        "us.amazon.nova-pro-v1:0": (0.80, 3.20),
        "us.amazon.nova-lite-v1:0": (0.06, 0.24),
        "us.amazon.nova-micro-v1:0": (0.035, 0.14),
        "amazon.titan-embed-text-v2:0": (0.02, 0.0),
    },
    # The Anthropic API, once its client exists: a model without a price is never called.
    "anthropic": {},
}


def _caps(provider: str) -> tuple[float, float, float]:
    """(per pull request, per day, total). The same for every provider until decided."""
    return MAX_PER_PR, MAX_PER_DAY, MAX_TOTAL


def provider_of(model: str) -> str:
    for provider, prices in PRICES.items():
        if model in prices:
            return provider
    raise KeyError(f"no price for model {model}")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_calls (
  id             INTEGER PRIMARY KEY,
  run_id         TEXT NOT NULL,
  pr             TEXT NOT NULL,
  role           TEXT NOT NULL,
  model          TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  key            TEXT NOT NULL,
  status         TEXT NOT NULL,  -- pending | ok | invalid | error
  request        TEXT NOT NULL,
  response       TEXT,
  input_tokens   INTEGER,
  output_tokens  INTEGER,
  cost           REAL NOT NULL,
  ms             INTEGER,
  created_at     TEXT NOT NULL
)
"""

_run: ContextVar[tuple[str, str]] = ContextVar("fangergate_llm_run", default=("", ""))


class BudgetExceeded(Exception):
    pass


def bind(run_id: str, pr: str) -> None:
    _run.set((run_id, pr.lower()))


def estimate_tokens(text: str) -> int:
    """High side of the token count: two ASCII characters each, other bytes one each."""
    ascii_chars = len(text.encode("ascii", "ignore"))
    return ascii_chars // 2 + len(text.encode(errors="replace")) - ascii_chars + 1


def cost_of(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = PRICES[provider_of(model)][model]  # unknown: no call at all
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


def _path() -> str:
    return os.environ.get("FANGERGATE_DB", "/data/fangergate.db")


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(_path(), timeout=30)
    connection.execute(_SCHEMA)
    return connection


class Entry:
    def __init__(self, row: int, model: str):
        self.row, self.model, self.start = row, model, time.monotonic()
        self.settled = False

    def done(
        self, input_tokens: int, output_tokens: int, response: str, status: str = "ok"
    ) -> float:
        cost = cost_of(self.model, input_tokens, output_tokens)
        self._update(status, response, input_tokens, output_tokens, cost)
        return cost

    def _update(self, status, response, input_tokens, output_tokens, cost) -> None:
        self.settled = True
        ms = round((time.monotonic() - self.start) * 1000)
        # cost None keeps the reservation: the call may have been billed.
        with closing(_connect()) as connection, connection:
            connection.execute(
                "UPDATE llm_calls SET status = ?, response = ?, input_tokens = ?,"
                " output_tokens = ?, cost = coalesce(?, cost), ms = ? WHERE id = ?",
                (status, response, input_tokens, output_tokens, cost, ms, self.row),
            )

    def invalid(self) -> None:
        """The answer was billed but must not be reused."""
        with closing(_connect()) as connection, connection:
            connection.execute(
                "UPDATE llm_calls SET status = 'invalid' WHERE id = ?", (self.row,)
            )

    def failed(self, reason: str, billed: bool = True) -> None:
        self._update("error", reason, None, None, None if billed else 0.0)


@contextmanager
def call(
    model: str,
    role: str,
    request: str,
    max_output: int,
    prompt_version: str = "",
    key: str = "",
):
    provider = provider_of(model)
    models = list(PRICES[provider])
    worst = cost_of(model, estimate_tokens(request), max_output)
    run_id, pr = _run.get()
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with closing(_connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        marks = ",".join("?" * len(models))
        of_pr, today, total = connection.execute(
            "SELECT total(CASE WHEN pr = ? THEN cost END),"
            " total(CASE WHEN substr(created_at, 1, 10) = ? THEN cost END),"
            f" total(cost) FROM llm_calls WHERE model IN ({marks})",
            (pr, now[:10], *models),
        ).fetchone()
        for spent, cap, name in zip(
            (of_pr, today, total), _caps(provider), ("pull request", "day", "total")
        ):
            if spent + worst > cap:
                raise BudgetExceeded(f"the cap per {name} would be passed")
        row = connection.execute(
            "INSERT INTO llm_calls (run_id, pr, role, model, prompt_version, key,"
            " status, request, cost, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
            (run_id, pr, role, model, prompt_version, key, request, worst, now),
        ).lastrowid
    entry = Entry(row, model)
    try:
        yield entry
    finally:
        if not entry.settled:
            entry.failed("not settled")


def reusable(key: str) -> str | None:
    """The stored response of an identical earlier call that gave a valid answer."""
    with closing(_connect()) as connection, connection:
        row = connection.execute(
            "SELECT response FROM llm_calls WHERE key = ? AND status = 'ok'"
            " ORDER BY id DESC LIMIT 1",
            (key,),
        ).fetchone()
    return row[0] if row else None


def run_cost(run_id: str) -> float:
    with closing(_connect()) as connection, connection:
        return connection.execute(
            "SELECT total(cost) FROM llm_calls WHERE run_id = ?", (run_id,)
        ).fetchone()[0]


def run_calls(run_id: str) -> list[dict]:
    """The paid calls of a run, by role and model. Never their content."""
    with closing(_connect()) as connection, connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT role, model, count(*) AS calls, sum(status <> 'ok') AS not_ok,"
            " total(input_tokens) AS input_tokens, total(output_tokens) AS output_tokens,"
            " total(cost) AS cost, total(ms) AS ms"
            " FROM llm_calls WHERE run_id = ? GROUP BY role, model ORDER BY min(id)",
            (run_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def spend() -> list[dict]:
    """Used against the caps, per provider that has a price list."""
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    result = []
    with closing(_connect()) as connection, connection:
        for provider, prices in PRICES.items():
            if not prices:
                continue
            marks = ",".join("?" * len(prices))
            day, total = connection.execute(
                "SELECT total(CASE WHEN substr(created_at, 1, 10) = ? THEN cost END),"
                f" total(cost) FROM llm_calls WHERE model IN ({marks})",
                (today, *prices),
            ).fetchone()
            pr_cap, day_cap, total_cap = _caps(provider)
            result.append(
                {
                    "provider": provider, "date": today,
                    "day": day, "day_cap": day_cap,
                    "total": total, "total_cap": total_cap,
                    "pr_cap": pr_cap,
                }
            )  # fmt: skip
    return result
