"""The prompts and the text the model reads. All pull request data is untrusted."""

import difflib
import hashlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from fangergate.domain.context import Context, ContextPart
from fangergate.domain.rule import Change
from fangergate.service.llm.schema import COMMITS, DESCRIPTION

_DIR = Path(__file__).parent / "prompts"
VERSION = "v1-" + hashlib.sha256(
    b"".join(p.read_bytes() for p in sorted(_DIR.rglob("*.md")))
).hexdigest()[:12]

_LANGUAGES = {
    ".py": "python", ".pyi": "python",
    ".ts": "typescript", ".tsx": "typescript", ".js": "typescript", ".jsx": "typescript",
    ".mjs": "typescript", ".cjs": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".go": "go", ".java": "java", ".cs": "csharp", ".rs": "rust",
    ".c": "c_cpp", ".h": "c_cpp", ".cc": "c_cpp", ".cpp": "c_cpp", ".cxx": "c_cpp",
    ".hpp": "c_cpp", ".hh": "c_cpp", ".rb": "ruby", ".php": "php",
}  # fmt: skip

CHUNK_TOKENS = 20_000  # of pull request data: three passes stay under 80k
CHARS_PER_TOKEN = 3
MAX_CLAIMS = 12_000  # characters, each of description and commit messages
_AROUND = 10


def language(path: str) -> str:
    return _LANGUAGES.get(PurePosixPath(path).suffix.lower(), "generic")


def system(role: str, languages: list[str]) -> str:
    """Instructions of one pass: common rules, the language guides, the role."""
    read = lambda name: (_DIR / name).read_text(encoding="utf-8")
    guides = [read(f"languages/{name}.md") for name in sorted(set(languages)) or ["generic"]]
    return "\n".join([read("common.md"), *guides, read(f"{role}.md")])


def lines(content: bytes | None) -> list[str]:
    return [] if content is None else content.decode(errors="replace").splitlines()


def document_lines(text: str) -> list[str]:
    return text[:MAX_CLAIMS].splitlines()


def numbered_diff(change: Change) -> list[str]:
    """Rows "old new mark code" of every hunk."""
    old, new = lines(change.base), lines(change.head)
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=len(old) + len(new) > 4000)
    rows = []

    def row(a: int | None, b: int | None, mark: str, code: str) -> None:
        rows.append(f"{a or '':>5} {b or '':>5} {mark} {code[:1000]}")

    for group in matcher.get_grouped_opcodes(_AROUND):
        rows.append("...")
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for k in range(i2 - i1):
                    row(i1 + k + 1, j1 + k + 1, " ", old[i1 + k])
                continue
            for i in range(i1, i2):
                row(i + 1, None, "-", old[i])
            for j in range(j1, j2):
                row(None, j + 1, "+", new[j])
    return rows


def _part(part: ContextPart) -> str:
    body = part.text
    if part.start_line > 0:
        body = "\n".join(
            f"{part.start_line + n:>5} | {text}" for n, text in enumerate(body.splitlines())
        )
    return f'<{part.kind} path="{_attribute(part.path)}">\n{body}\n</{part.kind}>'


def _attribute(value: str) -> str:
    return value.replace('"', "%22").replace("\n", "%0A").replace("<", "%3C").replace(">", "%3E")


@dataclass
class Chunk:
    data: str  # the <pull_request_data> element
    languages: list[str]
    omitted: list[str] = field(default_factory=list)


def chunks(
    changes: list[Change], context: Context, description: str, commits: list[str]
) -> list[Chunk]:
    """Split the pull request into calls. Every diff row is in one of them."""
    limit = CHUNK_TOKENS * CHARS_PER_TOKEN
    listing, claims, cut = [], [], []
    for change in changes:
        old = f' was="{_attribute(change.file.old_path)}"' if change.file.old_path else ""
        note = f' unreadable="{change.unreadable}"' if change.unreadable else ""
        if b"\0" in (change.base or b"") + (change.head or b""):
            note = ' unreadable="binary file"'
        listing.append(
            f'<changed path="{_attribute(change.file.path)}" change="{change.file.change}"{old}{note}/>'
        )
    for name, text in ((DESCRIPTION, description), (COMMITS, "\n\n".join(commits))):
        if len(text) > MAX_CLAIMS:
            cut.append(f"{name} after {MAX_CLAIMS} characters")
        body = "\n".join(f"{n:>5} | {t}" for n, t in enumerate(document_lines(text), 1))
        claims.append(f'<document path="{name}">\n{body}\n</document>')
    header = "\n".join(["<changed_files>", *listing, "</changed_files>", *claims])

    # Left out of the context: its diffs (the numbered diff below replaces them) and
    # its copy of the description and commit messages (the documents above).
    parts = [p for p in context.parts if p.kind != "diff" and (p.kind, p.path) != ("doc", "")]
    room = max(limit - len(header), limit // 4)

    # Diffs first, cut by rows when one file alone does not fit.
    groups: list[list[tuple[str, str]]] = [[]]
    size = 0
    for change in changes:
        if b"\0" in (change.base or b"") + (change.head or b""):
            continue
        rows = numbered_diff(change)
        path, start = change.file.path, 0
        while start < len(rows):
            end, length = start, 0
            while end < len(rows) and (end == start or length + len(rows[end]) < room * 2 // 3):
                length += len(rows[end]) + 1
                end += 1
            block = f'<diff path="{_attribute(path)}">\n' + "\n".join(rows[start:end]) + "\n</diff>"
            if groups[-1] and size + len(block) > room * 2 // 3:
                groups.append([])
                size = 0
            groups[-1].append((path, block))
            size += len(block)
            start = end

    result, shown = [], set()
    for group in groups:
        paths = {path for path, _ in group}
        blocks = [block for _, block in group]
        used = sum(map(len, blocks))
        # The user's notes, then this call's files, then the rest, by priority.
        order = lambda p: (p[1].kind != "note", p[1].path not in paths)
        for index, part in sorted(enumerate(parts), key=order):
            text = _part(part)
            if used + len(text) <= room:
                blocks.append(text)
                used += len(text)
                shown.add(index)
        languages = [language(path) for path in paths]
        result.append(Chunk("\n".join([header, *blocks]), languages))

    omitted = cut + list(context.omitted)
    omitted += [f"{p.kind} {p.path}" for i, p in enumerate(parts) if i not in shown]
    for chunk in result:
        note = "<omitted>\n" + "\n".join(map(_attribute, omitted)) + "\n</omitted>\n" if omitted else ""
        body = chunk.data + "\n" + note
        # Derived from the content, so the audited text cannot close the element.
        tag = hashlib.sha256(body.encode(errors="replace")).hexdigest()[:16]
        chunk.data = f'<pull_request_data id="{tag}">\n{body}</pull_request_data id="{tag}">'
        chunk.omitted = omitted
    return result
