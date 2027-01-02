"""The read-only tools the model may call, over the head commit."""

import os
import re
import subprocess

from fangergate.service.context import graph, repo
from fangergate.service.context.parse import EXTENSIONS
from fangergate.service.context.redact import redactor

MAX_CALLS = 20
MAX_LINES = 400
MAX_MATCHES = 50
MAX_LINE = 300
# What grep searches: code, documentation and configuration.
_TEXT = EXTENSIONS | set("md rst txt toml yml yaml json cfg ini sql sh html css xml".split())


def _spec(name: str, description: str, **properties) -> dict:
    required = [key for key in properties if key not in ("start", "end")]
    schema = {"type": "object", "properties": properties, "required": required}
    return {"toolSpec": {"name": name, "description": description, "inputSchema": {"json": schema}}}


_STRING = {"type": "string"}
_LINE = {"type": "integer", "minimum": 1}


class RepoTools:
    specs = [
        _spec(
            "read_file",
            f"Numbered lines of a file at the head commit, {MAX_LINES} at most per call.",
            path=_STRING, start=_LINE, end=_LINE,
        ),
        _spec(
            "grep",
            f"Search the head commit with a POSIX extended regex; {MAX_MATCHES} matches at most.",
            pattern=_STRING,
        ),
        _spec(
            "neighbors",
            "Symbols of a file, what it imports, who imports or calls it and its tests.",
            path=_STRING,
        ),
    ]  # fmt: skip

    def __init__(self, repo_dir: str, base_sha: str, head_sha: str):
        self.repo_dir, self.base_sha, self.head_sha = repo_dir, base_sha, head_sha
        self.calls = 0
        self._tree: dict[str, str] | None = None
        self._graph: graph.Graph | None = None
        self._fetched = False

    def call(self, name: str, arguments: dict) -> str:
        """The result as text. What the model got wrong comes back as text too."""
        if self.calls >= MAX_CALLS:
            return "error: tool call limit reached, answer with what you have"
        self.calls += 1
        tool = {"read_file": self.read_file, "grep": self.grep, "neighbors": self.neighbors}
        if name not in tool:
            return "error: unknown tool"
        try:
            return tool[name](**arguments)
        except (TypeError, ValueError):
            return "error: invalid arguments"

    @property
    def tree(self) -> dict[str, str]:
        if self._tree is None:
            self._tree = repo.tree(self.repo_dir, self.head_sha)
        return self._tree

    def _texts(self, paths: list[str]) -> dict[str, str]:
        blobs = repo.read(self.repo_dir, [self.tree[p] for p in paths])
        found = {p: blobs[self.tree[p]] for p in paths}
        return {p: c.decode(errors="replace") for p, c in found.items() if c and b"\0" not in c}

    def read_file(self, path: str, start: int = 1, end: int | None = None) -> str:
        if path not in self.tree:  # exact names of the commit only, never the disk
            return "error: no such file"
        text = self._texts([path]).get(path)
        if text is None:
            return "error: empty, binary or too large"
        lines = redactor([text])(text).splitlines()
        start = max(1, int(start))
        end = min(len(lines), start + MAX_LINES - 1, int(end or len(lines)))
        shown = [f"{n}: {lines[n - 1][:MAX_LINE]}" for n in range(start, end + 1)]
        return "\n".join([f"{path} ({len(lines)} lines)", *shown])

    def grep(self, pattern: str) -> str:
        if not isinstance(pattern, str) or not pattern or len(pattern) > 200 or "\0" in pattern:
            return "error: invalid pattern"
        searchable = [p for p in self.tree if p.rsplit(".", 1)[-1].lower() in _TEXT]
        if len(searchable) > graph.MAX_FILES:
            return "error: repository too large to search"
        if not self._fetched:  # one fetch for all, git grep would ask one by one
            repo.read(self.repo_dir, [self.tree[p] for p in searchable])
            self._fetched = True
        globs = [f":(icase)*.{extension}" for extension in sorted(_TEXT)]
        try:
            done = subprocess.run(
                ["git", "grep", "-z", "-n", "-I", "-E", "-m", "10", "--no-color",
                 "--no-textconv", "-e", pattern, self.head_sha, "--", *globs],
                cwd=self.repo_dir,
                env=os.environ | {"GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
                capture_output=True,
                timeout=20,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            return "error: the search took too long, use a simpler pattern"
        if done.returncode == 1:
            return "no matches"
        if done.returncode:
            return "error: invalid pattern"
        output = done.stdout.decode(errors="replace")
        matches = re.findall(r"[0-9a-f]+:([^\0]*)\0(\d+)\0([^\n]*)\n", output)
        shown = matches[:MAX_MATCHES]
        hide = redactor(list(self._texts(sorted({p for p, _, _ in shown} & self.tree.keys())).values()))
        lines = [f"{path}:{line}: {hide(text)[:MAX_LINE]}" for path, line, text in shown]
        if len(matches) > len(shown):
            lines.append(f"[{len(matches) - len(shown)} more matches not shown]")
        return "\n".join(lines)

    def neighbors(self, path: str) -> str:
        if path not in self.tree:
            return "error: no such file"
        if self._graph is None:
            base, _ = graph.base_graph(self.repo_dir, self.base_sha)
            self._graph = graph.head_graph(self.repo_dir, base, self.base_sha, self.head_sha)
        built = self._graph
        symbols = built.files.get(path, graph.File()).symbols

        def show(title: str, values) -> str:
            values = sorted(set(values))
            more = f" (+{len(values) - 40} more)" if len(values) > 40 else ""
            return f"{title}: {', '.join(values[:40]) or '-'}{more}"

        return "\n".join(
            [
                show("symbols", (f"{name} (line {line})" for _, name, line, _ in symbols)),
                show("imports", (e.dst for e in built.out(path, "imports"))),
                show("imported by", (e.src for e in built.into(path, "imports"))),
                show("called by", (f"{e.src}:{e.line} {e.name}" for e in built.into(path, "calls"))),
                show("tests", (e.src for e in built.into(path, "tests"))),
            ]
        )
