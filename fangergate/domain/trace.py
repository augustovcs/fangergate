"""What the rules really did during a run, collected while they run."""

from dataclasses import dataclass, field


@dataclass
class Trace:
    # (rule id, file) -> what the rule examined there
    notes: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    # Secret values seen anywhere. Only for redaction: never stored or returned.
    secrets: set[str] = field(default_factory=set)
    steps: list[dict] = field(default_factory=list)

    def note(self, rule: str, path: str, text: str) -> None:
        examined = self.notes.setdefault((rule, path), [])
        if text not in examined:
            examined.append(text)
