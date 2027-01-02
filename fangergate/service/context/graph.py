"""The repository graph: files, their symbols and how the files relate.

Facts of each file are cached by repository and object id, so a new run parses
only what changed. Edges are resolved from the facts of all files, because one
new file can change where another file's import points.
"""

import hashlib
import os
import posixpath
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from fangergate.service.context import repo
from fangergate.service.context.parse import EXTENSIONS, language, parse

VERSION = 1  # bump when parsing or resolution changes: the cache is rebuilt
MAX_FILES = 20_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, oid TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS symbols (
  path TEXT, kind TEXT, name TEXT, start INTEGER, end INTEGER);
CREATE TABLE IF NOT EXISTS refs (path TEXT, kind TEXT, name TEXT, line INTEGER);
CREATE TABLE IF NOT EXISTS edges (src TEXT, dst TEXT, kind TEXT, name TEXT, line INTEGER);
CREATE INDEX IF NOT EXISTS symbols_path ON symbols (path);
CREATE INDEX IF NOT EXISTS refs_path ON refs (path);
CREATE INDEX IF NOT EXISTS edges_dst ON edges (dst);
"""
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*$"
    r"|(_test|_spec|\.test|\.spec)\.\w+$|Tests?\.(java|cs|php)$"
)
_SCRIPT = ("javascript", "typescript", "tsx")


@dataclass
class File:
    symbols: list = field(default_factory=list)  # (kind, name, start, end)
    imports: list = field(default_factory=list)  # module as written
    calls: list = field(default_factory=list)  # (name, line)


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    kind: str  # imports | calls | tests
    name: str = ""
    line: int = 0


def is_test(path: str) -> bool:
    return bool(_TEST_PATH.search(path))


def _stem(path: str) -> str:
    return posixpath.splitext(path)[0]


class Graph:
    def __init__(self, files: dict[str, File]):
        self.files = files

    @cached_property
    def _by_suffix(self) -> dict[str, list[str]]:
        """Every trailing run of segments of each path, with and without extension."""
        index = defaultdict(list)
        for path in self.files:
            stem = _stem(path)
            names = {path, stem}
            if posixpath.basename(stem) in ("__init__", "index", "mod"):
                names.add(posixpath.dirname(stem))
            if language(path) == "go":  # a Go import names a directory
                names.add(posixpath.dirname(path))
            for name in names:
                parts = name.split("/")
                for start in range(len(parts)):
                    index["/".join(parts[start:])].append(path)
        return index

    def resolve(self, source: str, module: str) -> list[str]:
        """Files of the repository that `module`, written in `source`, may mean."""
        lang = language(source)
        here = posixpath.dirname(source)
        if lang == "python":
            dots = len(module) - len(module.lstrip("."))
            target = module.lstrip(".").replace(".", "/")
            if dots:
                base = here.split("/")[: len(here.split("/")) - dots + 1] if here else []
                target = "/".join([*base, target]).strip("/")
        elif lang in _SCRIPT:
            if module.startswith("."):
                target = posixpath.normpath(posixpath.join(here, module))
            elif module.startswith(("@/", "~/")):
                target = module[2:]
            else:
                return []  # a package, not a file of this repository
        elif module.startswith("./"):
            target = posixpath.normpath(posixpath.join(here, module))
        elif lang in ("c", "cpp", "ruby") or (lang == "php" and "/" in module):
            target = module
        elif lang == "rust":
            parts = [p for p in module.split("::") if p not in ("crate", "self", "super", "*")]
            target = "/".join(parts)
        elif lang == "go":
            target = module
        else:
            target = module.replace("\\", "/").replace(".", "/").strip("/")

        parts = target.split("/")
        tries = ["/".join(parts)]
        if lang in ("java", "csharp", "go", "php", "rust"):  # roots that are not folders
            tries += ["/".join(parts[i:]) for i in range(1, len(parts) - 1)]
        if len(parts) > 1 and lang != "go":  # the last part may be a symbol
            tries.append("/".join(parts[:-1]))
        if lang == "go" and len(parts) > 1:
            tries.append(parts[-1])
        for candidate in tries:
            found = [p for p in self._by_suffix.get(candidate, ()) if p != source]
            if found:
                return found
        return []

    @cached_property
    def edges(self) -> list[Edge]:
        defined = defaultdict(set)
        for path, file in self.files.items():
            for _, name, _, _ in file.symbols:
                defined[name].add(path)
        stems = defaultdict(list)
        for path in self.files:
            stems[posixpath.basename(_stem(path)).lower()].append(path)

        edges = set()
        for path, file in self.files.items():
            imported = {dst for module in file.imports for dst in self.resolve(path, module)}
            edges |= {Edge(path, dst, "imports") for dst in imported}
            own = {name for _, name, _, _ in file.symbols}
            used = set(imported)
            for name, line in file.calls:
                targets = defined.get(name)
                if not targets or name in own:
                    continue
                # Imported first, then the same package, then an unambiguous name.
                near = targets & imported or {
                    t for t in targets if posixpath.dirname(t) == posixpath.dirname(path)
                }
                for dst in near or (targets if len(targets) == 1 else ()):
                    edges.add(Edge(path, dst, "calls", name, line))
                    used.add(dst)
            if is_test(path):
                name = posixpath.basename(_stem(path)).lower()
                name = re.sub(r"^test_|(_test|_spec|\.test|\.spec|tests?)$", "", name)
                used |= set(stems.get(name, ()))
                edges |= {Edge(path, dst, "tests") for dst in used - {path} if not is_test(dst)}
        return sorted(edges, key=lambda e: (e.src, e.dst, e.kind, e.line, e.name))

    def into(self, path: str, kind: str) -> list[Edge]:
        return [e for e in self._in.get(path, ()) if e.kind == kind]

    def out(self, path: str, kind: str) -> list[Edge]:
        return [e for e in self._out.get(path, ()) if e.kind == kind]

    @cached_property
    def _in(self) -> dict[str, list[Edge]]:
        index = defaultdict(list)
        for edge in self.edges:
            index[edge.dst].append(edge)
        return index

    @cached_property
    def _out(self) -> dict[str, list[Edge]]:
        index = defaultdict(list)
        for edge in self.edges:
            index[edge.src].append(edge)
        return index


def cache_path(repo_dir: str) -> Path:
    """One database per repository, next to FangerGate's own."""
    database = Path(os.environ.get("FANGERGATE_DB", "/data/fangergate.db"))
    url = repo.origin(repo_dir) or str(Path(repo_dir).resolve())
    key = hashlib.sha256(url.lower().encode()).hexdigest()[:24]
    return database.parent / "graphs" / f"{key}.db"


def _sources(tree: dict[str, str]) -> dict[str, str]:
    found = {p: oid for p, oid in tree.items() if p.rsplit(".", 1)[-1].lower() in EXTENSIONS}
    # shortcut: a repository past the cap has a partial graph; page it if one appears.
    return dict(sorted(found.items())[:MAX_FILES])


def _parsed(repo_dir: str, wanted: dict[str, str]) -> dict[str, File]:
    blobs = repo.read(repo_dir, list(wanted.values()))
    return {path: File(*parse(path, blobs[oid] or b"")) for path, oid in wanted.items()}


def base_graph(repo_dir: str, sha: str) -> tuple[Graph, list[str]]:
    """The graph of `sha`, and the paths that had to be parsed this time."""
    current = _sources(repo.tree(repo_dir, sha))
    path = cache_path(repo_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=60)) as db, db:
        if db.execute("PRAGMA user_version").fetchone()[0] != VERSION:
            for table in ("files", "symbols", "refs", "edges"):
                db.execute(f"DROP TABLE IF EXISTS {table}")
            db.execute(f"PRAGMA user_version = {VERSION}")
        db.executescript(_SCHEMA)
        known = dict(db.execute("SELECT path, oid FROM files"))
        changed = {p: oid for p, oid in current.items() if known.get(p) != oid}
        stale = [(p,) for p in [*changed, *(known.keys() - current.keys())]]
        parsed = _parsed(repo_dir, changed)
        for table in ("files", "symbols", "refs"):
            db.executemany(f"DELETE FROM {table} WHERE path = ?", stale)
        db.executemany("INSERT INTO files VALUES (?, ?)", changed.items())
        for p, file in parsed.items():
            db.executemany(
                "INSERT INTO symbols VALUES (?, ?, ?, ?, ?)", [(p, *s) for s in file.symbols]
            )
            refs = [(p, "import", m, 0) for m in file.imports]
            refs += [(p, "call", name, line) for name, line in file.calls]
            db.executemany("INSERT INTO refs VALUES (?, ?, ?, ?)", refs)

        files = {p: File() for p, in db.execute("SELECT path FROM files ORDER BY path")}
        for p, *symbol in db.execute("SELECT * FROM symbols"):
            files[p].symbols.append(tuple(symbol))
        for p, kind, name, line in db.execute("SELECT * FROM refs"):
            if kind == "import":
                files[p].imports.append(name)
            else:
                files[p].calls.append((name, line))
        graph = Graph(files)
        if stale:
            db.execute("DELETE FROM edges")
            db.executemany(
                "INSERT INTO edges VALUES (?, ?, ?, ?, ?)",
                [(e.src, e.dst, e.kind, e.name, e.line) for e in graph.edges],
            )
    return graph, sorted(changed)


def head_graph(repo_dir: str, base: Graph, base_sha: str, head_sha: str) -> Graph:
    """The base graph with the files of the pull request as they are at head."""
    before = _sources(repo.tree(repo_dir, base_sha))
    after = _sources(repo.tree(repo_dir, head_sha))
    files = {p: f for p, f in base.files.items() if p in after}
    changed = {p: oid for p, oid in after.items() if before.get(p) != oid}
    return Graph(files | _parsed(repo_dir, changed))
