"""The parts of a review, ordered by priority; the engine splits them into calls."""

import re
from collections import Counter

from fangergate.domain.context import Context, ContextPart
from fangergate.service import workspace
from fangergate.service.context import graph, rag, repo
from fangergate.service.context.parse import language
from fangergate.service.context.redact import redactor

PART = 12_000  # characters: a longer text becomes consecutive parts, so each fits a call
LINE = 2_000
TOTAL = 2_000_000  # characters, changed files included
EXTRA = 150_000  # characters of tests and users, which the pull request did not touch
MAX_TESTS = 10
MAX_USERS = 20
AROUND = 8  # lines shown on each side of a use
_LOCK = re.compile(r"(^|/)(package-lock\.json|[^/]*\.lock|pnpm-lock\.yaml|go\.sum)$")
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)


def _decode(content: bytes | None) -> str | None:
    if content is None or b"\0" in content:
        return None
    return content.decode(errors="replace")


def _split(text: str, start: int):
    """(text, first line) pieces of at most PART characters, cut between lines."""
    piece, size, first = [], 0, start
    for number, line in enumerate(text.splitlines()):
        if len(line) > LINE:
            line = line[:LINE] + " [cut]"
        if piece and size + len(line) > PART:
            yield "\n".join(piece), first
            piece, size, first = [], 0, start + number if start else 0
        piece.append(line)
        size += len(line) + 1
    if piece:
        yield "\n".join(piece), first


def _touched(file: graph.File, ranges: list[tuple[int, int]]) -> set[str]:
    return {
        name
        for _, name, start, end in file.symbols
        if any(first <= end and last >= start for first, last in ranges)
    }


def _windows(lines: list[str], at: list[int]):
    """Numbered excerpts around each line of `at`, overlapping ones joined."""
    spans: list[list[int]] = []
    for line in sorted(set(at)):
        first, last = max(1, line - AROUND), min(len(lines), line + AROUND)
        if spans and first <= spans[-1][1] + 1:
            spans[-1][1] = last
        else:
            spans.append([first, last])
    return [("\n".join(lines[first - 1 : last]), first) for first, last in spans]


def build_context(
    repo_dir: str,
    base_sha: str,
    head_sha: str,
    description: str,
    commits: list[str],
    notes: str,
    embed: rag.Embedder | None = None,
) -> Context:
    omitted: list[str] = []
    start = repo.git(repo_dir, "merge-base", base_sha, head_sha).strip()
    raw = repo.git(repo_dir, "diff", "--raw", "-z", "-M", "--no-abbrev", start, head_sha)
    entries = workspace.parse_raw(raw)
    changed = {p for file, *_ in entries for p in (file.path, file.old_path) if p}

    base, _ = graph.base_graph(repo_dir, start)
    head = graph.head_graph(repo_dir, base, start, head_sha)
    head_tree = repo.tree(repo_dir, head_sha)

    blobs = repo.read(
        repo_dir,
        [oid for _, *sides in entries for mode, oid in sides if mode.startswith("100")],
    )
    texts: dict[str, str] = {}  # path at head -> content
    scanned = [description, notes, *commits]
    diffs, names = [], {}
    for file, (old_mode, old_oid), (new_mode, new_oid) in entries:
        old = _decode(blobs.get(old_oid)) if old_mode.startswith("100") else None
        new = _decode(blobs.get(new_oid)) if new_mode.startswith("100") else None
        scanned += [old or "", new or ""]
        if new is not None:
            texts[file.path] = new
        if old is None and new is None:
            omitted.append(f"{file.path}: not text, too large, a link or a submodule")
            continue
        paths = [p for p in (file.old_path, file.path) if p]
        args = ("diff", "-M", "--no-ext-diff", "--no-textconv", "--no-color")
        diff = repo.git(
            repo_dir, "--literal-pathspecs", *args, "-U5", start, head_sha, "--", *paths
        )
        diffs.append((file.path, diff))
        exact = repo.git(
            repo_dir, "--literal-pathspecs", *args, "-U0", start, head_sha, "--", *paths
        )
        removed, added = [], []
        for a, b, c, d in _HUNK.findall(exact):
            removed.append((int(a), int(a) + int(b or 1) - 1))
            added.append((int(c), int(c) + max(int(d or 1), 1) - 1))
        was = base.files.get(file.old_path or file.path, graph.File())
        now = head.files.get(file.path, graph.File())
        names[file.path] = _touched(was, removed) | _touched(now, added)

    # Unchanged files that test or use what changed. The base graph still knows
    # the callers of what the pull request removed.
    tests: Counter[str] = Counter()  # changed files each one tests
    users: dict[str, set[int]] = {}
    about = []
    for file, *_ in entries:
        olds = file.old_path or file.path
        found = head.into(file.path, "tests") + base.into(olds, "tests")
        here = {e.src for e in found} - changed
        tests.update(here)
        calls = head.into(file.path, "calls") + base.into(olds, "calls")
        for edge in calls:
            if edge.src not in changed and edge.name in names.get(file.path, ()):
                users.setdefault(edge.src, set()).add(edge.line)
        importers = sorted({e.src for e in head.into(file.path, "imports")})
        if language(file.path):
            about.append(
                f"{file.path} ({file.change})\n"
                f"  symbols touched: {', '.join(sorted(names.get(file.path, ()))[:40]) or '-'}\n"
                f"  imported by: {', '.join(importers[:20]) or '-'}\n"
                f"  unchanged tests: {', '.join(sorted(here)[:20]) or '-'}"
            )

    ranked = sorted(tests, key=lambda p: (-tests[p], p))
    tests_shown = ranked[:MAX_TESTS]
    users_shown = sorted(set(users) - set(tests_shown))[:MAX_USERS]
    omitted += [f"{p}: related test over the limit" for p in ranked[MAX_TESTS:]]
    extra = [p for p in [*tests_shown, *users_shown, "README.md"] if p in head_tree]
    more = repo.read(repo_dir, [head_tree[p] for p in extra])
    for path in extra:
        if (text := _decode(more[head_tree[path]])) is not None:
            texts.setdefault(path, text)
            scanned.append(text)

    matches = []
    if embed := embed or rag.titan():
        added_lines = [
            line[1:]
            for _, diff in diffs
            for line in diff.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ]
        symbols = sorted(set().union(*names.values()))
        query = "\n".join([description[:1_000], " ".join(symbols)[:1_000], *added_lines])
        hide = redactor(scanned)
        matches, left_out = rag.related(
            repo_dir, start, base, changed, hide(query), embed
        )
        omitted += left_out

    hide = redactor(scanned + [diff for _, diff in diffs])
    parts: list[ContextPart] = []
    size = {"total": 0, "extra": 0}

    def add(kind: str, path: str, text: str, line: int = 0) -> None:
        for piece, first in _split(hide(text), line):
            bucket = "extra" if kind in ("test", "usage") else "total"
            if size["total"] + len(piece) > TOTAL or (
                bucket == "extra" and size["extra"] + len(piece) > EXTRA
            ):
                omitted.append(f"{path or kind}: over the size limit ({kind})")
                return
            size["total"] += len(piece)
            if bucket == "extra":
                size["extra"] += len(piece)
            parts.append(ContextPart(kind, path, piece, first))

    add("note", "", notes)
    add("doc", "", f"Pull request description:\n{description}" if description else "")
    add("doc", "", "Commit messages:\n" + "\n---\n".join(commits) if commits else "")
    for path, diff in diffs:
        add("diff", path, diff)
    for file, *_ in entries:
        if file.path in texts:
            if _LOCK.search(file.path):
                omitted.append(f"{file.path}: lock file, only its diff is sent")
            else:
                add("file", file.path, texts[file.path], 1)
    for path in tests_shown:
        add("test", path, texts.get(path, ""), 1)
    for path in users_shown:
        lines = texts.get(path, "").splitlines()
        for text, first in _windows(lines, [n for n in users[path] if n <= len(lines)]):
            add("usage", path, text, first)
    add("graph", "", "\n".join(about))
    for path, first, text in matches:
        add("rag", path, text, first)
    if "README.md" not in changed:
        add("doc", "README.md", texts.get("README.md", "")[:PART], 1)
    return Context(parts, omitted)
