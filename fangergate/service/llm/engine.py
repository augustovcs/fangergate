"""Finder, refuter and judge over one pull request."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass

from fangergate.domain.catalog import REASONS
from fangergate.domain.context import Context
from fangergate.domain.rule import Change
from fangergate.domain.run import Violation
from fangergate.service import ledger
from fangergate.service.llm import prompts, schema
from fangergate.service.llm.bedrock import Failure

CHUNK_INPUT = 80_000  # input tokens of one chunk, all passes together
MAX_OUTPUT = {"finder": 4000, "refuter": 2500, "judge": 2500}
TOOL_ROUNDS = 4
_STOPPED = {"content_filtered", "guardrail_intervened"}
_SHOWN_LINES = 8


@dataclass
class Settings:
    model: str  # the finder
    check_model: str  # refuter and judge
    head_sha: str = ""
    force: bool = False  # call again even when a stored answer exists


def lookup_for(
    changes: list[Change],
    description: str,
    commits: list[str],
    read: Callable[[str], bytes | None] = lambda path: None,
) -> schema.Lookup:
    """Where a finding may point: both versions of changed files, the claims, the head tree."""
    changed = {c.file.path: c for c in changes}

    def lookup(path: str, side: str) -> list[str] | None:
        if path in (prompts.DESCRIPTION, prompts.COMMITS):
            text = description if path == prompts.DESCRIPTION else "\n\n".join(commits)
            return prompts.document_lines(text) if side == "head" else None
        if path in changed:
            content = changed[path].head if side == "head" else changed[path].base
        else:
            content = read(path) if side == "head" else None
        return None if content is None else prompts.lines(content)

    return lookup


class _Review:
    def __init__(self, client, settings: Settings, redact: Callable[[str], str], tools):
        self.client, self.settings, self.redact, self.tools = client, settings, redact, tools
        self.used = 0  # input tokens of the current chunk
        self.passes: dict[str, dict] = {}  # what each pass did, over all chunks

    def count(self, role: str, what: str, number: int = 1) -> None:
        done = self.passes.setdefault(role, {"calls": 0, "reused": 0, "count": 0})
        done[what] += number

    def _send(self, role: str, model: str, request: dict) -> tuple[dict, Callable]:
        """One call, or its stored answer. Returns the answer and how to mark it invalid."""
        text = json.dumps(request, sort_keys=True)
        key = hashlib.sha256(f"{self.settings.head_sha}\n{text}".encode()).hexdigest()
        if not self.settings.force:
            stored = ledger.reusable(key)
            if stored is not None:
                self.count(role, "reused")
                return json.loads(stored), lambda: None
        try:
            with ledger.call(
                model, role, text, MAX_OUTPUT[role], prompts.VERSION, key
            ) as entry:
                self.count(role, "calls")
                try:
                    answer = self.client.converse(request)
                except Failure as failure:
                    entry.failed(failure.kind, failure.billed)
                    raise
                usage = answer["usage"]
                kept = {"output": answer["output"], "stopReason": answer["stopReason"]}
                input_tokens = sum(
                    usage.get(name, 0)
                    for name in ("inputTokens", "cacheReadInputTokens", "cacheWriteInputTokens")
                )
                self.used += input_tokens
                entry.done(input_tokens, usage["outputTokens"], self.redact(json.dumps(kept)))
        except ledger.BudgetExceeded as error:
            raise Failure("budget") from error
        except KeyError as error:  # no price for the model
            raise Failure("configuration") from error
        return kept, entry.invalid

    def ask(
        self,
        role: str,
        model: str,
        system: str,
        user: str,
        report: dict,
        check: Callable[[object], tuple[object, list[str]]],
        tools=None,
    ):
        """Run one pass until it reports. An invalid report is retried once."""
        name = report["toolSpec"]["name"]
        specs = [s if "toolSpec" in s else {"toolSpec": s} for s in tools.specs] if tools else []
        messages = [{"role": "user", "content": [{"text": user}]}]
        rounds, retried, last = 0, False, 0
        while True:
            # Another tool round costs about the last call again, then two more passes.
            explore = bool(specs) and rounds < TOOL_ROUNDS and self.used + 3 * last < CHUNK_INPUT
            request = {
                "modelId": model,
                "system": [{"text": system}],
                "messages": messages,
                "inferenceConfig": {"maxTokens": MAX_OUTPUT[role], "temperature": 0},
                "toolConfig": {
                    "tools": [report, *specs],
                    "toolChoice": {"any": {}} if explore else {"tool": {"name": name}},
                },
            }
            before = self.used
            answer, invalid = self._send(role, model, request)
            last = self.used - before
            if answer["stopReason"] in _STOPPED:
                invalid()
                raise Failure("refused")
            message = answer["output"]["message"]
            uses = [block["toolUse"] for block in message["content"] if "toolUse" in block]
            reported = next((u for u in uses if u["name"] == name), None)
            if reported is None and uses and explore:
                rounds += 1
                results = [
                    _result(u, self.redact(tools.call(u["name"], u["input"]))) for u in uses
                ]
                messages = [*messages, message, {"role": "user", "content": results}]
                continue
            if reported is None:
                errors, value = [f"call {name}"], None
            else:
                value, errors = check(reported["input"])
            if answer["stopReason"] == "max_tokens":
                errors = [*errors, "the answer was cut off; be brief"]
            if not errors:
                return value
            invalid()
            if retried:
                raise Failure("invalid-answer" if uses else "refused")
            retried = True
            problem = self.redact("Rejected: " + "; ".join(errors[:20]) + f". Call {name} again.")
            if uses:
                reply = [_result(u, problem, "error") for u in uses]
                messages = [*messages, message, {"role": "user", "content": reply}]
            else:
                messages = [{"role": "user", "content": [{"text": user}, {"text": problem}]}]


def _result(use: dict, text: str, status: str = "success") -> dict:
    return {
        "toolResult": {
            "toolUseId": use["toolUseId"],
            "content": [{"text": text}],
            "status": status,
        }
    }


def candidates(findings: list[schema.Finding], lookup, refuted: dict | None = None) -> str:
    listed = []
    for number, finding in enumerate(findings):
        item = {"id": number, **finding.__dict__}
        item["cited"] = _cited(finding, lookup)
        if refuted is not None:
            item["refuter_says"] = "refuted" if refuted[number] else "could not refute"
        listed.append(item)
    return "<candidates>\n" + json.dumps(listed, indent=1) + "\n</candidates>"


def _cited(finding: schema.Finding, lookup) -> str:
    lines = lookup(finding.path, finding.side) or []
    end = min(finding.line_end, finding.line_start + _SHOWN_LINES - 1)
    return "\n".join(
        f"{n}: {lines[n - 1][:200]}" for n in range(finding.line_start, end + 1)
    )


def violation(finding: schema.Finding, lookup, redact: Callable[[str], str]) -> Violation:
    """What is stored and shown: catalogue text and the cited code, no model text."""
    severity, message = REASONS[finding.code]
    return Violation(
        finding.code,
        finding.path,
        finding.line_start,
        "violated",
        redact(f"{message}\n{_cited(finding, lookup)}"),
        "new" if finding.side == "head" else "old",
        severity,
        finding.line_end,
    )


def review(
    client,
    settings: Settings,
    chunks: list[prompts.Chunk],
    lookup: schema.Lookup,
    redact: Callable[[str], str] = lambda text: text,
    tools=None,
    passes: dict | None = None,
) -> list[schema.Finding]:
    """The findings that survive the three passes. Raises Failure.

    `passes` is filled as the passes run, so it says how far a failed review got.
    """
    work = _Review(client, settings, redact, tools)
    if passes is not None:
        work.passes = passes
    kept: list[schema.Finding] = []
    for chunk in chunks:
        work.used = 0
        data = redact(chunk.data)
        found = work.ask(
            "finder", settings.model, prompts.system("finder", chunk.languages), data,
            schema.REPORT_FINDINGS, lambda a: schema.check_findings(a, lookup), tools,
        )  # fmt: skip
        work.count("finder", "count", len(found))
        if not found:
            continue
        ids = range(len(found))
        refuted = work.ask(
            "refuter", settings.check_model, prompts.system("refuter", chunk.languages),
            data + "\n" + redact(candidates(found, lookup)), schema.REPORT_REFUTATIONS,
            lambda a: schema.check_verdicts(a, "refuted", ids),
        )  # fmt: skip
        supported = work.ask(
            "judge", settings.check_model, prompts.system("judge", chunk.languages),
            data + "\n" + redact(candidates(found, lookup, refuted)), schema.REPORT_JUDGEMENT,
            lambda a: schema.check_verdicts(a, "supported", ids),
        )  # fmt: skip
        work.count("refuter", "count", sum(refuted.values()))
        work.count("judge", "count", sum(supported.values()))
        kept += [f for n, f in enumerate(found) if supported[n] and f not in kept]
    return kept
