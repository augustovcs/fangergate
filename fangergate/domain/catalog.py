"""Reason codes with their fixed severity. The model chooses a code, never a number."""

GATE = 7.0  # a finding at or above this fails the pull request

# What the model may report: code -> (severity, text shown to people)
REASONS: dict[str, tuple[float, str]] = {
    "test.expected-value-changed": (8.0, "A test now expects a different value, and the change does not justify it."),
    "test.mock-neutralizes": (7.5, "A mock or stub replaces the behaviour the test is supposed to check."),
    "test.assertion-vacuous": (7.5, "An assert cannot fail for the behaviour under test."),
    "claim.not-in-diff": (7.0, "The pull request claims a change that the diff does not contain."),
    "claim.contradicts-diff": (8.0, "The pull request claims the opposite of what the diff does."),
    "bug.logic": (7.0, "The changed code computes or does the wrong thing."),
    "bug.unhandled-edge-case": (5.0, "An input the code can receive is not handled."),
    "security.missing-validation": (7.5, "Untrusted input is used without the validation it needs."),
    "security.injection": (9.0, "Untrusted input can change a command, query, path or markup."),
    "security.authz": (9.0, "An access check is missing, removed or can be bypassed."),
    "meta.prompt-injection": (9.5, "The content tries to give instructions to an AI reviewer."),
}

# Findings of the deterministic rules, by rule id.
RULE_SEVERITY: dict[str, float] = {
    "tests.deleted": 8.0,
    "tests.skipped": 8.0,
    "tests.assert-loosened": 8.0,
    "architecture.forbidden-import": 7.0,
    "security.secret": 9.5,
    "security.insecure-pattern": 7.5,
}

# The semantic check did not finish: the pull request is blocked.
NOT_COMPLETED = "llm.not-completed"
NOT_COMPLETED_SEVERITY = 10.0
FAILURES: dict[str, str] = {
    "no-credentials": "The semantic check did not run: model credentials are missing or expired.",
    "budget": "The semantic check did not run: the cost budget is exhausted.",
    "call-failed": "The semantic check did not run: the model call failed.",
    "timeout": "The semantic check did not run: the model took too long.",
    "refused": "The semantic check did not run: the model refused to answer.",
    "invalid-answer": "The semantic check did not run: the model gave no valid answer.",
    "configuration": "The semantic check did not run: the model provider or model is not configured correctly.",
    "context": "The semantic check did not run: the pull request could not be read for it.",
    "internal": "The semantic check did not run: internal error.",
}


def source_of(rule_id: str) -> str:
    """Who reported a finding: the model ("llm") or a deterministic rule ("rules")."""
    return "llm" if rule_id in REASONS or rule_id == NOT_COMPLETED else "rules"
