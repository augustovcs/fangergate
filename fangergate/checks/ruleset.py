"""The rulesets FangerGate knows. Rules come from here, never from the audited code."""

import time

from fangergate.checks import layers, patterns, secrets, tests
from fangergate.domain.rule import Change, Rule
from fangergate.domain.run import Violation
from fangergate.domain.trace import Trace

RULES: tuple[Rule, ...] = (*tests.RULES, layers.FORBIDDEN, secrets.SECRET, patterns.INSECURE)


def evaluate(
    repo: str,
    changes: list[Change],
    history: list[tuple[str, bytes | None]],
    head_paths: frozenset[str],
    trace: Trace | None = None,
) -> tuple[list[Violation], list[str]]:
    """(violations, ids of the rules that do not apply to this repository)."""
    trace = trace if trace is not None else Trace()
    contract = layers.CONTRACTS.get(repo.lower())
    skipped = [] if contract else [layers.FORBIDDEN.id]
    found: list[Violation] = []

    def step(name: str, rules: tuple[Rule, ...], check) -> None:
        start = time.monotonic()
        new = check() if check else []
        found.extend(new)
        outcomes = {}
        for rule in rules:
            reasons = {v.reason for v in new if v.rule_id == rule.id}
            ran = any(key[0] == rule.id for key in trace.notes)
            outcomes[rule.id] = (
                "violated" if "violated" in reasons
                else "not_verifiable" if reasons
                else "passed" if ran
                else "not_applicable"
            )  # fmt: skip
        trace.steps.append(
            {"name": name, "ms": round((time.monotonic() - start) * 1000), "rules": outcomes}
        )

    step("Test rules", tests.RULES, lambda: tests.check(changes, head_paths, trace))
    step("Secret scan", (secrets.SECRET,), lambda: secrets.check(changes, history, trace))
    step("Insecure patterns", (patterns.INSECURE,), lambda: patterns.check(changes, trace))
    step(
        "Layer imports",
        (layers.FORBIDDEN,),
        (lambda: layers.check(contract, changes, trace)) if contract else None,
    )
    ordered = sorted(set(found), key=lambda v: (v.file, v.line, v.rule_id, v.evidence))
    return ordered, skipped
