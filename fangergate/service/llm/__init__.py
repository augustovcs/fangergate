"""The semantic check of a run: an LLM for what the rules cannot decide.

It fails closed: whatever stops it (no credentials, budget, refusal, a bug) becomes
a finding that fails the pull request, with a fixed reason. Only
FANGERGATE_LLM_PROVIDER=off turns it off, and the run says so.
"""

import logging
import os
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field

from fangergate.checks import secrets
from fangergate.domain.catalog import FAILURES, NOT_COMPLETED, NOT_COMPLETED_SEVERITY
from fangergate.domain.context import Context
from fangergate.domain.rule import Change
from fangergate.domain.run import Violation
from fangergate.service import ledger, views
from fangergate.service.llm import engine, prompts
from fangergate.service.llm.bedrock import Bedrock, Failure

CHECK = "llm.review"  # its name among the skipped rules
DEFAULT_MODEL = "us.amazon.nova-2-lite-v1:0"
# A provider is a client with converse(request) -> response in Bedrock's Converse
# shape, raising Failure, plus its prices and caps in ledger.PRICES. A second one
# (the Anthropic API, key in ANTHROPIC_API_KEY) translates that shape and is added here.
PROVIDERS = {"bedrock": Bedrock}


@dataclass
class Outcome:
    outcome: str  # for the run's step
    violations: list[Violation] = field(default_factory=list)
    model: str | None = None
    prompt_version: str | None = None
    disabled: bool = False
    findings: list = field(default_factory=list)  # schema.Finding, as the judge left them
    failure: str = ""  # a key of catalog.FAILURES when it did not finish
    passes: dict = field(default_factory=dict)  # role -> calls, reused, count
    omitted: list[str] = field(default_factory=list)  # left out or not analysed


def _not_completed(kind: str) -> Violation:
    return Violation(
        NOT_COMPLETED, "", 0, "not_verifiable", FAILURES[kind],
        severity=NOT_COMPLETED_SEVERITY,
    )  # fmt: skip


def check(
    changes: list[Change],
    pr_text: Callable[[], tuple[str, list[str]]],
    head_sha: str,
    known_secrets: set[str],
    build: Callable[[str, list[str]], tuple[Context, object]],
    read: Callable[[str], bytes | None] = lambda path: None,
    force: bool = False,
) -> Outcome:
    """`build(description, commits)` returns (context, read-only tools or None)."""
    provider = os.environ.get("FANGERGATE_LLM_PROVIDER", "").strip() or "bedrock"
    if provider == "off":
        return Outcome("disabled by FANGERGATE_LLM_PROVIDER", disabled=True)
    model = os.environ.get("FANGERGATE_LLM_MODEL", "").strip() or DEFAULT_MODEL
    check_model = os.environ.get("FANGERGATE_LLM_CHECK_MODEL", "").strip() or model
    outcome = Outcome(
        "",
        model=model if model == check_model else f"{model}, {check_model}",
        prompt_version=prompts.VERSION,
    )
    step = "configuration"
    try:
        if provider not in PROVIDERS or any(
            m not in ledger.PRICES[provider] for m in (model, check_model)
        ):
            raise Failure("configuration")
        client = PROVIDERS[provider]()
        step = "context"
        description, commits = pr_text()
        context, tools = build(description, commits)
        # Everything the model gets, and everything stored, is redacted with these.
        texts = [description, *commits, *(part.text for part in context.parts)]
        found_secrets = known_secrets | secrets.find([t.encode(errors="replace") for t in texts])
        redact = lambda text: views.redact(text, found_secrets)
        step = "internal"
        chunks = prompts.chunks(changes, context, description, commits)
        left_out = chunks[-1].omitted if chunks else []
        unread = [
            f"{c.file.path}: {c.unreadable or 'binary file'}, not analysed"
            for c in changes
            if c.unreadable or b"\0" in (c.base or b"") + (c.head or b"")
        ]
        outcome.omitted = [redact(text) for text in [*unread, *left_out]]
        lookup = engine.lookup_for(changes, description, commits, read)
        settings = engine.Settings(model, check_model, head_sha, force)
        findings = engine.review(client, settings, chunks, lookup, redact, tools, outcome.passes)
        outcome.findings = findings
        outcome.violations = [engine.violation(f, lookup, redact) for f in findings]
        outcome.outcome = f"{len(findings)} findings in {len(chunks)} calls per pass"
        if left_out:
            outcome.outcome += f", {len(left_out)} context items left out"
    except Failure as failure:
        outcome.failure = failure.kind
        outcome.violations = [_not_completed(failure.kind)]
        outcome.outcome = f"not completed: {failure.kind}"
    except Exception as error:
        # No exception message: it may quote content of the audited repository.
        logging.getLogger(__name__).error(
            "semantic check failed: %s\n%s",
            type(error).__name__,
            "".join(traceback.format_tb(error.__traceback__)),
        )
        kind = "context" if step == "context" else "internal"
        outcome.failure = kind
        outcome.violations = [_not_completed(kind)]
        outcome.outcome = f"not completed: {kind}"
    return outcome
