"""Forbidden imports between layers, read from the syntax tree.

The contract is FangerGate's (layers.toml): the audited repository cannot edit it.
"""

import ast
import tomllib
from pathlib import Path, PurePosixPath

from fangergate.domain.rule import Change, Rule, not_verifiable, violated
from fangergate.domain.run import Violation
from fangergate.domain.trace import Trace

FORBIDDEN = Rule(
    "architecture.forbidden-import", "No new import from a layer to a higher one"
)

CONTRACTS: dict[str, dict] = tomllib.loads(
    (Path(__file__).parent / "layers.toml").read_text(encoding="utf-8")
)


def check(
    contract: dict, changes: list[Change], trace: Trace | None = None
) -> list[Violation]:
    root, layers = contract["root"], contract["layers"]
    package = PurePosixPath(root).name
    found = []
    for change in changes:
        path = change.file.path
        layer = _layer_of_file(path, root, layers)
        if layer is None or change.file.change == "deleted":
            continue
        if change.unreadable:
            found.append(not_verifiable(FORBIDDEN.id, path, change.unreadable))
            continue
        old_path = change.file.old_path or path
        try:
            new = _imports(change.head, path, root)
            # A file that moved between layers brings all its imports as new.
            old = (
                _imports(change.base, old_path, root)
                if _layer_of_file(old_path, root, layers) == layer
                else {}
            )
        except (SyntaxError, ValueError, RecursionError):
            why = "the file could not be parsed"
            found.append(not_verifiable(FORBIDDEN.id, path, why))
            continue
        if trace is not None:
            added = len(new.keys() - old.keys())
            what = f"{len(new)} imports read as layer {layer}, {added} of them new"
            trace.note(FORBIDDEN.id, path, what)
        for name in new.keys() - old.keys():
            parts = name.split(".")
            if len(parts) < 2 or parts[0] != package or parts[1] not in layers:
                continue
            if layers.index(parts[1]) < layers.index(layer):
                evidence = f"{layer} imports {parts[1]}: {name}"
                found.append(violated(FORBIDDEN.id, path, new[name], evidence))
    return found


def _layer_of_file(path: str, root: str, layers: list[str]) -> str | None:
    if not (path.startswith(root + "/") and path.endswith(".py")):
        return None
    first = path[len(root) + 1 :].split("/")[0].removesuffix(".py")
    return first if first in layers else None


def _imports(source: bytes | None, path: str, root: str) -> dict[str, int]:
    """Absolute name of everything imported, with its line."""
    if source is None:
        return {}
    package = PurePosixPath(root).name
    # The package a relative import starts from.
    here = [package, *PurePosixPath(path[len(root) + 1 :]).parts[:-1]]
    found: dict[str, int] = {}
    for node in ast.walk(ast.parse(source)):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            prefix = here[: len(here) - node.level + 1] if node.level else []
            module = ".".join(prefix + ([node.module] if node.module else []))
            names = [f"{module}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Call) and node.args:
            called = getattr(node.func, "attr", getattr(node.func, "id", ""))
            target = getattr(node.args[0], "value", None)
            if called in ("import_module", "__import__") and isinstance(target, str):
                names = [target]
        for name in names:
            found.setdefault(name, node.lineno)
    return found
