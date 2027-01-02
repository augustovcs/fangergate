"""What the LLM stage reads about a pull request. All of it is untrusted data."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ContextPart:
    kind: str  # diff | file | test | usage | doc | graph | rag | note
    path: str  # "" when the part is not about one file
    text: str
    start_line: int  # line of the first line of `text`, 0 when it has no lines


@dataclass(frozen=True)
class Context:
    parts: list[ContextPart] = field(default_factory=list)  # by priority
    omitted: list[str] = field(default_factory=list)  # what did not fit or was not read
