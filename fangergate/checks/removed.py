"""Was the code a deleted test exercised removed in the same pull request?

The answer is yes only when every piece of project code the test used can be
shown, from the syntax trees, to be gone. Anything else is a no.
"""

import ast
import builtins
import posixpath
import re
from collections.abc import Iterator

from fangergate.domain.rule import Change

# Where an import may start from. Other layouts are unknown, so they are doubtful.
_ROOTS = ("", "src/")
# Imports that cannot reach project code by themselves.
_HARMLESS = set(
    """collections contextlib copy dataclasses datetime decimal enum fractions
    functools io itertools json math mock pathlib pytest random re string textwrap
    time types typing unittest uuid""".split()
)
# Builtins that can reach code or files by a name built at run time.
_REACHING = {"__import__", "compile", "eval", "exec", "getattr", "globals", "locals", "open", "vars"}
_BUILTINS = set(dir(builtins)) - _REACHING
_FIXTURES = {"capfd", "caplog", "capsys", "monkeypatch", "recwarn", "tmp_path", "tmpdir"}
_DOTTED = re.compile(r"[A-Za-z_]\w*(\.\w+)*")
_Definition = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


class Codebase:
    """The Python files before and after the pull request."""

    def __init__(self, changes: list[Change], head_paths: frozenset[str]):
        self.head = head_paths
        before = set(head_paths)
        self.by_base_path: dict[str, Change] = {}
        for change in changes:
            path, status = change.file.path, change.file.change
            old = change.file.old_path or path
            if status in ("added", "renamed"):
                before.discard(path)
            if status != "added":
                before.add(old)
                self.by_base_path[old] = change
        self.base = frozenset(before)
        self.changes = changes

    def removed(self, test: ast.FunctionDef, module: ast.Module, path: str, method: bool) -> bool:
        """`module` is the test file, at `path`, as it was before the change."""
        try:
            references = _references(test, module, path, method)
            if references is None:
                return False
            new_names, new_bodies = self._new_definitions()
            gone = False
            for name, optional in references:
                parts = name.split(".")
                if not self._is_project(parts[0]):
                    if optional or parts[0] in _HARMLESS:
                        continue
                    return False
                if not self._gone(parts, new_names, new_bodies):
                    return False
                gone = True
            return gone
        except (SyntaxError, ValueError, RecursionError):
            return False

    def _files(self, parts: list[str], paths: frozenset[str]) -> list[str]:
        stem = "/".join(parts)
        candidates = (root + stem + end for root in _ROOTS for end in (".py", "/__init__.py"))
        return [path for path in candidates if path in paths]

    def _is_package(self, parts: list[str], paths: frozenset[str]) -> bool:
        prefixes = tuple(f"{root}{'/'.join(parts)}/" for root in _ROOTS)
        return any(p.startswith(prefixes) and p.endswith(".py") for p in paths)

    def _is_project(self, top: str) -> bool:
        return bool(self._files([top], self.base)) or self._is_package([top], self.base)

    def _gone(self, parts: list[str], new_names: set[str], new_bodies: set[str]) -> bool:
        """`parts` is a dotted reference into the project, such as shop.cart.total."""
        length = len(parts)
        while length and not (
            self._files(parts[:length], self.base) or self._is_package(parts[:length], self.base)
        ):
            length -= 1
        module, rest = parts[:length], parts[length:]
        files = self._files(module, self.base) if module else []
        if len(files) != 1:
            return False
        change = self.by_base_path.get(files[0])
        if change is None or change.unreadable:
            return False  # untouched: still there

        if not (self._files(module, self.head) or self._is_package(module, self.head)):
            if change.file.change != "deleted" or self._rebound(module):
                return False
            lost = _definitions(ast.parse(change.base))
            return not (lost.keys() & new_names) and not (_bodies(lost) & new_bodies)

        if not rest or change.file.change != "modified":
            return False
        symbol = rest[0]
        defined = _definitions(ast.parse(change.base))
        if symbol not in defined or _may_bind(ast.parse(change.head), symbol):
            return False
        return symbol not in new_names and not (_bodies({symbol: defined[symbol]}) & new_bodies)

    def _rebound(self, module: list[str]) -> bool:
        """The parent package now gives the removed module's name to something."""
        for path in self._files(module[:-1], self.head) if len(module) > 1 else []:
            for change in self.changes:
                if change.file.path == path and change.head is not None:
                    return _may_bind(ast.parse(change.head), module[-1])
        return False

    def _new_definitions(self) -> tuple[set[str], set[str]]:
        """Names and bodies the pull request defines: where code may have moved."""
        names: set[str] = set()
        bodies: set[str] = set()
        for change in self.changes:
            if not change.file.path.endswith(".py") or change.file.change == "deleted":
                continue
            if change.unreadable:
                raise ValueError("cannot tell where code went")
            new = _definitions(ast.parse(change.head))
            old = _definitions(ast.parse(change.base)) if change.base is not None else {}
            added = {name: node for name, node in new.items() if name not in old}
            names |= added.keys()
            bodies |= _bodies(added)
        return names, bodies


def _statements(body: list) -> Iterator[ast.stmt]:
    """Module-level statements, also the ones under if, try or with."""
    for node in body:
        yield node
        if not isinstance(node, _Definition):
            for name in ("body", "orelse", "finalbody", "handlers"):
                yield from _statements(getattr(node, name, []))


def _definitions(module: ast.Module) -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}
    for node in _statements(module.body):
        if isinstance(node, _Definition):
            found[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for target in getattr(node, "targets", None) or [node.target]:
                if isinstance(target, ast.Name):
                    found[target.id] = node
    return found


def _bodies(definitions: dict[str, ast.AST]) -> set[str]:
    """Identity of functions and classes without their name, to spot a rename."""
    return {
        ast.dump(ast.Module(node.body, []))
        for node in definitions.values()
        if isinstance(node, _Definition)
    }


def _may_bind(module: ast.Module, name: str) -> bool:
    for node in ast.walk(module):
        match node:
            case ast.alias() if node.name == "*" or (node.asname or node.name.split(".")[0]) == name:
                return True
            case ast.Name(id="globals" | "setattr" | "__getattr__") | ast.Constant(value="__getattr__"):
                return True
            case ast.Name(id=found, ctx=ast.Store()) if found == name:
                return True
            case ast.Attribute(attr="modules", value=ast.Name(id="sys")):
                return True
        if isinstance(node, _Definition) and node.name in (name, "__getattr__"):
            return True
    return False


def _imports(nodes: Iterator[ast.AST], path: str) -> dict[str, str] | None:
    """Local name to what it imports; None when that cannot be known."""
    found: dict[str, str] = {}
    folder = posixpath.dirname(path)
    for node in nodes:
        if isinstance(node, ast.Import):
            bound = [
                (a.asname, a.name) if a.asname else (a.name.split(".")[0],) * 2
                for a in node.names
            ]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                parts = folder.split("/") if folder else []
                if node.level - 1 > len(parts):
                    return None
                parts = parts[: len(parts) - node.level + 1]
                module = ".".join(parts + ([module] if module else []))
                module = module.removeprefix("src.")
            if any(a.name == "*" for a in node.names):
                return None
            bound = [(a.asname or a.name, f"{module}.{a.name}".lstrip(".")) for a in node.names]
        else:
            continue
        for local, target in bound:
            if found.setdefault(local, target) != target:
                return None
    return found


def _chains(node: ast.AST) -> Iterator[tuple[str, list[str]]]:
    """Every name used, with the attributes read from it: ('shop', ['cart', 'total'])."""
    root, attributes = node, []
    while isinstance(root, ast.Attribute):
        attributes.append(root.attr)
        root = root.value
    if isinstance(root, ast.Name):
        yield root.id, attributes[::-1]
        return
    for child in ast.iter_child_nodes(node):
        yield from _chains(child)


def _references(
    test: ast.FunctionDef, module: ast.Module, path: str, method: bool
) -> list[tuple[str, bool]] | None:
    """(dotted name, optional) of what the test uses; None when in doubt.

    Optional references come from strings, which count only if they name the project.
    """
    text = ast.dump(module)
    if "autouse" in text or "usefixtures" in text:
        return None
    statements = list(_statements(module.body))
    imports = _imports([*statements, *ast.walk(test)], path)
    if imports is None:
        return None

    inside = list(ast.walk(test))
    parametrized = {
        name.strip()
        for d in test.decorator_list
        if isinstance(d, ast.Call) and d.args and ast.unparse(d.func).endswith("parametrize")
        for name in str(getattr(d.args[0], "value", "")).split(",")
    }
    local = {n.id for n in inside if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    local |= {n.name for n in inside if isinstance(n, ast.ExceptHandler) and n.name}
    local |= {n.name for n in inside if isinstance(n, _Definition) and n is not test}
    own = test.args
    parameters = [a.arg for a in own.posonlyargs + own.args + own.kwonlyargs]
    allowed = _FIXTURES | parametrized | ({"self"} if method else set())
    if own.vararg or own.kwarg or not set(parameters) <= allowed:
        return None  # a fixture may reach anything
    local |= {n.arg for n in inside if isinstance(n, ast.arg)}
    shadowed = _definitions(module).keys()

    found: list[tuple[str, bool]] = []
    for name, attributes in _chains(test):
        if method and name == "self":
            if not attributes or not attributes[0].startswith(("assert", "fail", "subTest")):
                return None
        elif name in imports:
            found.append((".".join([imports[name], *attributes]), False))
        elif name in shadowed and name not in local:
            return None  # a helper or global of the test file may use anything
        elif name not in local and name not in _BUILTINS:
            return None
    found += [
        (n.value, True)
        for n in inside
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and _DOTTED.fullmatch(n.value)
    ]
    return found
