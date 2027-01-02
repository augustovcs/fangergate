"""The rulesets FangerGate knows. Rules come from here, never from the audited code."""

from fangergate.checks import layers, patterns, secrets, tests
from fangergate.domain.rule import Change, Rule
from fangergate.domain.run import Violation

RULES: tuple[Rule, ...] = (*tests.RULES, layers.FORBIDDEN, secrets.SECRET, patterns.INSECURE)


def evaluate(
    repo: str,
    changes: list[Change],
    history: list[tuple[str, bytes | None]],
    head_paths: frozenset[str],
) -> tuple[list[Violation], list[str]]:
    """(violations, ids of the rules that do not apply to this repository)."""
    found = tests.check(changes, head_paths) + secrets.check(changes, history)
    found += patterns.check(changes)
    skipped = []
    contract = layers.CONTRACTS.get(repo.lower())
    if contract:
        found += layers.check(contract, changes)
    else:
        skipped.append(layers.FORBIDDEN.id)
    ordered = sorted(set(found), key=lambda v: (v.file, v.line, v.rule_id, v.evidence))
    return ordered, skipped
