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

VERSION = 4  # bump when parsing or resolution changes: the cache is rebuilt
MAX_FILES = 20_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, oid TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS symbols (
  path TEXT, kind TEXT, name TEXT, start INTEGER, end INTEGER);
CREATE TABLE IF NOT EXISTS refs (path TEXT, kind TEXT, name TEXT, line INTEGER);
CREATE INDEX IF NOT EXISTS symbols_path ON symbols (path);
CREATE INDEX IF NOT EXISTS refs_path ON refs (path);
"""
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*$"
    r"|(_test|_spec|\.test|\.spec)\.\w+$|Tests?\.(java|cs|php)$"
)
_SCRIPT = ("javascript", "typescript", "tsx")
_JS_SUFFIX = re.compile(r"\.[mc]?jsx?$")
# Languages whose files may import and call one another.
_FAMILIES = dict.fromkeys(_SCRIPT, "script") | {"c": "c", "cpp": "c"}
# Where the last part of a module may name a symbol of the file, not a file.
_NAMES_SYMBOLS = ("python", "java", "csharp", "rust", "php")
# File names that say nothing about what a test of the same name covers.
_GENERIC = frozenset({"", "__init__", "index", "mod", "main", "lib"})
MAX_NAMESAKES = 3


@dataclass
class File:
    symbols: list = field(default_factory=list)  # (kind, name, start, end)
    imports: list = field(default_factory=list)  # module as written
    calls: list = field(default_factory=list)  # (name, line)


@dataclass(frozen=True, slots=True)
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


def _family(path: str) -> str | None:
    lang = language(path)
    return _FAMILIES.get(lang, lang)


def _above(path: str, name: str) -> str:
    """The folders of `path` that come before `name`, one of its trailing runs."""
    for base in (path, _stem(path), posixpath.dirname(path)):
        if base == name or base.endswith("/" + name):
            return base[: -len(name)].rstrip("/")
    return ""


def _shared(a: str, b: str) -> int:
    """How many leading folders two paths have in common."""
    count = 0
    for x, y in zip(a.split("/")[:-1], b.split("/")[:-1]):
        if x != y:
            break
        count += 1
    return count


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

    @cached_property
    def _go_modules(self) -> dict[str, str]:
        """Directory of each Go module of the repository, from its go.mod."""
        found = {}
        for path in sorted(self.files, key=lambda p: (p.count("/"), p), reverse=True):
            if posixpath.basename(path) == "go.mod" and self.files[path].imports:
                found[self.files[path].imports[0]] = posixpath.dirname(path)
        return found

    @cached_property
    def _packages(self) -> dict[str, list[str]]:
        """The Go files of each directory that another package can import."""
        index = defaultdict(list)
        for path in self.files:
            if path.endswith(".go") and not path.endswith("_test.go"):
                index[posixpath.dirname(path)].append(path)
        return index

    def _go(self, module: str) -> list[str]:
        parts = module.split("/")
        for end in range(len(parts), 0, -1):
            root = self._go_modules.get("/".join(parts[:end]))
            if root is not None:
                return self._packages.get(posixpath.join(root, *parts[end:]).rstrip("/"), [])
        return self._packages.get(f"vendor/{module}", [])  # else the standard library

    def _crate(self, source: str) -> str:
        """The folder of the Rust crate of `source`, "" when it is not known."""
        parts = source.split("/")[:-1]
        while parts:
            root = "/".join(parts) + "/"
            if f"{root}lib.rs" in self.files or f"{root}main.rs" in self.files:
                return root
            parts.pop()
        return ""

    def resolve(self, source: str, module: str) -> list[str]:
        """Files of the repository that `module`, written in `source`, may mean."""
        lang = language(source)
        if lang is None:
            return []
        if lang == "go" and self._go_modules:
            return [p for p in self._go(module) if p != source]
        here = posixpath.dirname(source)
        exact = False  # a path from the root of the repository, not a suffix
        if lang == "python":
            dots = len(module) - len(module.lstrip("."))
            target = module.lstrip(".").replace(".", "/")
            if dots:
                exact = True
                base = here.split("/")[: len(here.split("/")) - dots + 1] if here else []
                target = "/".join([*base, target]).strip("/")
        elif lang in _SCRIPT:
            if module.startswith("."):
                exact = True
                target = posixpath.normpath(posixpath.join(here, module))
                target = "" if target == "." else target
            elif module.startswith(("@/", "~/")):
                target = module[2:]
            else:
                return []  # a package, not a file of this repository
        elif module.startswith("./"):
            exact = True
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
        tries = [target]
        if lang in _SCRIPT and _JS_SUFFIX.search(target):  # "./a.js" is written for a.ts
            tries.append(_JS_SUFFIX.sub("", target))
        if lang == "rust" and exact and posixpath.basename(_stem(source)) not in _GENERIC:
            tries.insert(0, f"{_stem(source)}/{posixpath.basename(target)}")  # `mod x;`
        if lang in ("java", "csharp", "go", "php", "rust"):  # roots that are not folders
            tries += ["/".join(parts[i:]) for i in range(1, len(parts) - 1)]
        if len(parts) > 1 and lang in _NAMES_SYMBOLS:
            tries.append("/".join(parts[:-1]))
        family = _family(source)
        for candidate in tries:
            found = [
                p
                for p in self._by_suffix.get(candidate, ())
                if p != source and _family(p) == family
            ]
            if exact:
                found = [p for p in found if not _above(p, candidate)]
            elif lang == "python":  # `import json` is not a json.py deep in a package
                found = [
                    p
                    for p in found
                    if not (top := _above(p, candidate)) or f"{top}/__init__.py" not in self.files
                ]
            if module.startswith("crate::") and (root := self._crate(source)):
                found = [p for p in found if p.startswith(root)]
            if found:
                near = max(_shared(source, p) for p in found)
                return [p for p in found if _shared(source, p) == near]
        return []

    @cached_property
    def edges(self) -> list[Edge]:
        defined = defaultdict(set)  # (family, name) -> files
        beside = defaultdict(set)  # (family, directory, name) -> files
        for path, file in self.files.items():
            family, folder = _family(path), posixpath.dirname(path)
            for _, name, _, _ in file.symbols:
                defined[family, name].add(path)
                beside[family, folder, name].add(path)
        stems = defaultdict(list)
        for path in self.files:
            stems[posixpath.basename(_stem(path)).lower()].append(path)

        edges = set()
        for path, file in self.files.items():
            imported = {dst for module in file.imports for dst in self.resolve(path, module)}
            edges |= {Edge(path, dst, "imports") for dst in imported}
            own = {name for _, name, _, _ in file.symbols}
            used = set(imported)
            family, folder = _family(path), posixpath.dirname(path)
            for name, line in file.calls:
                targets = defined.get((family, name))
                if not targets or name in own:
                    continue
                # Imported first, then the same package, then an unambiguous name.
                near = targets & imported or beside.get((family, folder, name))
                for dst in near or (targets if len(targets) == 1 else ()):
                    edges.add(Edge(path, dst, "calls", name, line))
                    used.add(dst)
            if is_test(path):
                name = posixpath.basename(_stem(path)).lower()
                name = re.sub(r"^test_|(_test|_spec|\.test|\.spec|tests?)$", "", name)
                used |= set(self._namesakes(path, stems.get(name, ()) if name not in _GENERIC else ()))
                edges |= {Edge(path, dst, "tests") for dst in used - {path} if not is_test(dst)}
        return sorted(edges, key=lambda e: (e.src, e.dst, e.kind, e.line, e.name))

    def _namesakes(self, test: str, candidates) -> list[str]:
        """The files a test is named after: the closest ones, none when too many tie."""
        folders = set(test.split("/")[:-1])
        scored = {
            p: (_shared(test, p), len(folders & set(p.split("/")[:-1])))
            for p in candidates
            if _family(p) == _family(test) and not is_test(p)
        }
        best = max(scored.values(), default=None)
        found = [p for p, score in scored.items() if score == best]
        return found if len(found) <= MAX_NAMESAKES else []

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


def _sources(tree: dict[str, str], limit: int | None = MAX_FILES) -> dict[str, str]:
    found = {
        p: oid
        for p, oid in tree.items()
        if p.rsplit(".", 1)[-1].lower() in EXTENSIONS or posixpath.basename(p) == "go.mod"
    }
    # shortcut: a repository past the cap has a partial graph; page it if one appears.
    return dict(sorted(found.items())[:limit])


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
    return Graph(files), sorted(changed)


def head_graph(repo_dir: str, base: Graph, base_sha: str, head_sha: str) -> Graph:
    """The base graph with the files of the pull request as they are at head.

    What the pull request changed is parsed even past MAX_FILES.
    """
    before = _sources(repo.tree(repo_dir, base_sha), None)
    after = _sources(repo.tree(repo_dir, head_sha), None)
    files = {p: f for p, f in base.files.items() if p in after}
    changed = {p: oid for p, oid in after.items() if before.get(p) != oid}
    return Graph(files | _parsed(repo_dir, changed))
