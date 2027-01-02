"""The rulesets FangerGate knows. Rules come from here, never from the audited code."""

from fangergate.checks import tests
from fangergate.domain.rule import Change, Rule
from fangergate.domain.run import Violation

_CHECKS = (tests,)

RULES: tuple[Rule, ...] = tuple(rule for module in _CHECKS for rule in module.RULES)


def evaluate(changes: list[Change]) -> list[Violation]:
    """Every broken or unconfirmed rule of the default ruleset."""
    found = [violation for module in _CHECKS for violation in module.check(changes)]
    return sorted(set(found), key=lambda v: (v.file, v.line, v.rule_id, v.evidence))
