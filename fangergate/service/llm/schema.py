"""The shape of each pass's answer, and the checks code applies on top of it."""

from collections.abc import Callable
from dataclasses import dataclass

from fangergate.domain.catalog import REASONS

MAX_SPAN = 40  # lines one finding may cite
# Reserved paths: the description and the commit messages are not files.
DESCRIPTION = "PR_DESCRIPTION"
COMMITS = "COMMIT_MESSAGES"
# Only these codes can be about the text alone: every other one needs code.
_TEXT_CODES = ("meta.prompt-injection", "claim.not-in-diff", "claim.contradicts-diff")
_KEYS = {"code", "path", "line_start", "line_end", "side"}
_SIDES = ("head", "base")


@dataclass(frozen=True)
class Finding:
    code: str
    path: str
    line_start: int
    line_end: int
    side: str


def _tool(name: str, description: str, key: str, item: dict) -> dict:
    return {
        "toolSpec": {
            "name": name,
            "description": description,
            # Nova accepts only type, properties and required at the top.
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "analysis": {"type": "string", "description": "Brief reasoning, never shown"},
                        key: {"type": "array", "items": item},
                    },
                    "required": [key],
                }
            },
        }
    }


def _object(**properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties)}


REPORT_FINDINGS = _tool(
    "report_findings",
    "Report the candidate findings. Call once, with an empty list when there are none.",
    "findings",
    _object(
        code={"type": "string", "enum": list(REASONS)},
        path={"type": "string"},
        line_start={"type": "integer"},
        line_end={"type": "integer"},
        side={"type": "string", "enum": list(_SIDES)},
    ),
)
REPORT_REFUTATIONS = _tool(
    "report_refutations",
    "Say for every candidate id whether the data disproves it.",
    "verdicts",
    _object(id={"type": "integer"}, refuted={"type": "boolean"}),
)
REPORT_JUDGEMENT = _tool(
    "report_judgement",
    "Say for every candidate id whether the cited code demonstrates it.",
    "verdicts",
    _object(id={"type": "integer"}, supported={"type": "boolean"}),
)

# (path, side) -> the lines of that version, None when there is no such file.
Lookup = Callable[[str, str], list[str] | None]


def check_findings(answer: object, lookup: Lookup) -> tuple[list[Finding], list[str]]:
    """(findings, errors). Any error rejects the answer."""
    items = answer.get("findings") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        return [], ['the answer needs a "findings" array']
    found, errors = [], []
    for number, item in enumerate(items):
        error = _problem(item, lookup)
        if error:
            errors.append(f"finding {number}: {error}")
        else:
            finding = Finding(**{key: item[key] for key in _KEYS})
            if finding not in found:
                found.append(finding)
    return found, errors


def _problem(item: object, lookup: Lookup) -> str:
    if not isinstance(item, dict) or set(item) != _KEYS:
        return f"needs exactly the fields {', '.join(sorted(_KEYS))}"
    if item["code"] not in REASONS:
        return "unknown code"
    if item["side"] not in _SIDES:
        return 'side must be "head" or "base"'
    start, end = item["line_start"], item["line_end"]
    if type(start) is not int or type(end) is not int or not 1 <= start <= end:
        return "line_start and line_end must be integers, 1 <= line_start <= line_end"
    if end - start >= MAX_SPAN:
        return f"cites more than {MAX_SPAN} lines"
    if item["path"] in (DESCRIPTION, COMMITS) and item["code"] not in _TEXT_CODES:
        return "this code must cite a file of the repository"
    lines = lookup(item["path"], item["side"]) if isinstance(item["path"], str) else None
    if lines is None:
        return "no such file on that side"
    if end > len(lines):
        return f"the file has only {len(lines)} lines"
    return ""


def check_verdicts(answer: object, key: str, ids: range) -> tuple[dict[int, bool], list[str]]:
    items = answer.get("verdicts") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        return {}, ['the answer needs a "verdicts" array']
    verdicts = {}
    for item in items:
        if not (
            isinstance(item, dict)
            and type(item.get("id")) is int
            and type(item.get(key)) is bool
        ):
            return {}, [f'each verdict needs an integer "id" and a boolean "{key}"']
        verdicts[item["id"]] = item[key]
    if set(verdicts) != set(ids):
        return {}, [f"give one verdict for each candidate id: {list(ids)}"]
    return verdicts, []
