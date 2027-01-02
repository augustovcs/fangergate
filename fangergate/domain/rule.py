"""Rules, the evidence they read and what they find."""

from dataclasses import dataclass

from fangergate.domain.run import ChangedFile, Violation


@dataclass(frozen=True)
class Rule:
    id: str
    description: str


@dataclass(frozen=True)
class Change:
    """A changed file with its content at the merge base and at the head."""

    file: ChangedFile
    base: bytes | None = None
    head: bytes | None = None
    unreadable: str = ""  # why the content could not be read


def violated(rule: str, file: str, line: int, evidence: str) -> Violation:
    return Violation(rule, file, line, "violated", evidence)


def not_verifiable(rule: str, file: str, evidence: str) -> Violation:
    return Violation(rule, file, 0, "not_verifiable", evidence)
