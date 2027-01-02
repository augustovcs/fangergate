"""Weakened Python tests: deleted, newly skipped or with looser asserts.

Everything here reads the syntax tree; nothing is imported or executed.
"""

import ast
import copy
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from fangergate.checks.asserts import asserts, constants, dotted, loosened, show
from fangergate.checks.pytest_config import CONFIG_FILES, narrowed
from fangergate.checks.removed import Codebase
from fangergate.domain.rule import Change, Rule, not_verifiable, violated
from fangergate.domain.run import Violation

DELETED = Rule(
    "tests.deleted",
    "No test or parametrized case is removed while the code it used is still there",
)
SKIPPED = Rule("tests.skipped", "No existing test is newly skipped or disabled")
LOOSENED = Rule("tests.assert-loosened", "No assert of a test is removed or weakened")
RULES = (DELETED, SKIPPED, LOOSENED)

_PYTHON_TEST = re.compile(r"test_.*\.py|.*_test\.py|tests\.py|conftest\.py")
_MARKER = re.compile(
    r"((pytest\.)?mark\.(skip|skipif|xfail)"
    r"|(unittest\.)?(skip|skipIf|skipUnless|expectedFailure))"
)
_SKIP_CALLS = {
    "pytest.skip", "pytest.xfail", "pytest.importorskip", "self.skipTest",
    "unittest.SkipTest", "SkipTest", "skip", "xfail",
}  # fmt: skip

@dataclass
class _Test:
    path: str
    name: str
    node: ast.FunctionDef | ast.AsyncFunctionDef
    skips: dict[str, ast.AST]
    cases: int | None  # parametrized cases; None when not a literal list
    module: ast.Module
    origin: str  # path of the file before the change
    method: bool
    plain: bool  # no class around it that could run other code


def check(
    changes: list[Change], head_paths: frozenset[str] = frozenset()
) -> list[Violation]:
    found: list[Violation] = []
    before: dict[tuple[str, str], _Test] = {}
    after: dict[tuple[str, str], _Test] = {}
    for change in changes:
        path = change.file.path
        old_path = change.file.old_path or path
        if PurePosixPath(path).name in CONFIG_FILES:
            found += _configuration(change, head_paths)
            continue
        was_test = _is_python_test(old_path)
        is_test = _is_python_test(path)
        if not (was_test or is_test):
            continue
        if change.unreadable:
            found += _unknown(path, change.unreadable)
            continue
        try:
            base = _parse(change.base) if was_test else None
            head = _parse(change.head) if is_test else None
        except (SyntaxError, ValueError, RecursionError):
            found += _unknown(path, "the file could not be parsed")
            continue
        if base:
            before |= {(path, t.name): t for t in _tests(path, base, old_path)}
        if head:
            after |= {(path, t.name): t for t in _tests(path, head, path)}
        if PurePosixPath(path).name == "conftest.py" and head:
            found += _conftest(path, base, head)

    pairs, deleted = _pair(before, after)
    code = Codebase(changes, head_paths)
    for test in deleted:
        if test.plain and code.removed(test.node, test.module, test.origin, test.method):
            continue  # removed together with the code it tested
        found.append(
            violated(DELETED.id, test.path, test.node.lineno, f"{test.name} was removed")
        )
    for old, new in pairs:
        found += _compare(old, new)
    return found


def _configuration(change: Change, head_paths: frozenset[str]) -> list[Violation]:
    path = change.file.path
    if change.unreadable:
        return [not_verifiable(SKIPPED.id, path, change.unreadable)]
    try:
        less = narrowed(path, change.base, change.head, head_paths)
    except ValueError:
        why = "the pytest configuration could not be parsed"
        return [not_verifiable(SKIPPED.id, path, why)]
    return [violated(SKIPPED.id, path, line, evidence) for evidence, line in less]


def _unknown(path: str, why: str) -> list[Violation]:
    return [not_verifiable(rule.id, path, why) for rule in RULES]


def _is_python_test(path: str) -> bool:
    return bool(_PYTHON_TEST.fullmatch(PurePosixPath(path).name))


def _parse(source: bytes | None) -> ast.Module | None:
    return None if source is None else ast.parse(source)


def _pair(before: dict, after: dict) -> tuple[list, list]:
    """Match tests by place, then by name (moved), then by body (renamed)."""
    pairs = [(before[key], after[key]) for key in before.keys() & after.keys()]
    gone = [t for key, t in sorted(before.items()) if key not in after]
    new = [t for key, t in sorted(after.items()) if key not in before]
    for same in (lambda t: t.name, lambda t: ast.dump(ast.Module(t.node.body, []))):
        index: dict[str, list[_Test]] = {}
        for test in new:
            index.setdefault(same(test), []).append(test)
        left = []
        for test in gone:
            if index.get(same(test)):
                match = index[same(test)].pop()
                new.remove(match)
                pairs.append((test, match))
            else:
                left.append(test)
        gone = left
    return pairs, gone


def _compare(old: _Test, new: _Test) -> list[Violation]:
    found = []
    line = new.node.lineno
    for key in new.skips.keys() - old.skips.keys():
        evidence = f"{new.name} is now skipped: {show(new.skips[key])}"
        found.append(violated(SKIPPED.id, new.path, line, evidence))
    if old.cases is not None and new.cases is None:
        found.append(
            not_verifiable(DELETED.id, new.path, f"cases of {new.name} are not a literal")
        )
    elif old.cases is not None and new.cases < old.cases:
        evidence = f"{new.name} went from {old.cases} to {new.cases} cases"
        found.append(violated(DELETED.id, new.path, line, evidence))
    before = asserts(old.node, constants(old.module))
    after = asserts(new.node, constants(new.module))
    for reason, evidence, where in loosened(before, after):
        evidence = f"{new.name}: {evidence}"
        found.append(Violation(LOOSENED.id, new.path, where or line, reason, evidence))
    return found


def _tests(path: str, module: ast.Module, origin: str) -> list[_Test]:
    found: dict[str, _Test] = {}

    def visit(body: list, prefix: str, skips: dict, plain: bool) -> None:
        skips = skips | _scope_skips(body)
        for node in body:
            if isinstance(node, ast.ClassDef):
                bases = " ".join(dotted(base) for base in node.bases)
                if "Test" in node.name or "Test" in bases:
                    inherited = skips | _decorator_skips(node)
                    inner = plain and _is_plain(node)
                    visit(node.body, f"{prefix}{node.name}::", inherited, inner)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("test"):
                    name = prefix + node.name
                    own = skips | _decorator_skips(node) | _call_skips(node)
                    found[name] = _Test(
                        path, name, node, own, _cases(node),
                        module, origin, bool(prefix), plain,
                    )  # fmt: skip
            # A later binding replaces the function: pytest never sees it.
            elif isinstance(node, (ast.Assign, ast.Delete)):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        found.pop(prefix + target.id, None)

    visit(module.body, "", {}, True)
    return list(found.values())


def _is_plain(node: ast.ClassDef) -> bool:
    """A class holding only tests: no setup, fixtures, data or special base."""
    bases = {dotted(base) for base in node.bases}
    return (
        not node.decorator_list
        and bases <= {"object", "TestCase", "unittest.TestCase"}
        and all(
            isinstance(item, ast.ClassDef)
            or getattr(item, "name", "").startswith("test")
            or isinstance(getattr(item, "value", None), ast.Constant)
            and isinstance(item, ast.Expr)
            for item in node.body
        )
    )


def _key(node: ast.AST) -> str:
    """Identity of a skip: changing only its reason text is not a new skip."""
    if isinstance(node, ast.Call):
        node = copy.copy(node)
        node.keywords = [k for k in node.keywords if k.arg != "reason"]
        if dotted(node).rsplit(".", 1)[-1] in ("skip", "xfail", "skipTest", "SkipTest"):
            node.args = []
    return ast.dump(node)


def _markers(node: ast.AST):
    """Skip markers anywhere inside an expression, such as pytest.param marks."""
    if _MARKER.fullmatch(dotted(node)):
        yield node
        return
    for child in ast.iter_child_nodes(node):
        yield from _markers(child)


def _decorator_skips(node: ast.AST) -> dict[str, ast.AST]:
    found = {}
    for decorator in node.decorator_list:
        for marker in _markers(decorator):
            key = _key(marker)
            while key in found:  # a second skipped case is one more skip
                key += "+"
            found[key] = marker
    return found


def _call_skips(node: ast.AST) -> dict[str, ast.AST]:
    return {
        _key(call): call
        for call in ast.walk(node)
        if isinstance(call, ast.Call) and dotted(call) in _SKIP_CALLS
    }


def _scope_skips(body: list) -> dict[str, ast.AST]:
    """What disables every test of a module or class."""
    found = {}
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Assign):
            names = [dotted(target) for target in node.targets]
            if "pytestmark" in names:
                found |= {_key(m): m for m in _markers(node.value)}
            if "__test__" in names and getattr(node.value, "value", None) is False:
                found["__test__"] = node
        found |= _call_skips(node)
    return found


def _conftest(path: str, base: ast.Module | None, head: ast.Module) -> list[Violation]:
    def disabling(module: ast.Module | None) -> dict[str, ast.AST]:
        if module is None:
            return {}
        found = _call_skips(module)
        for node in ast.walk(module):
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.Call)):
                if "collect_ignore" in ast.dump(node):
                    found[ast.dump(node)] = node
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _drops(node):
                found[ast.dump(node)] = node
            if isinstance(node, ast.Call) and dotted(node).endswith("add_marker"):
                found |= {_key(m): m for a in node.args for m in _markers(a)}
        return found

    old, new = disabling(base), disabling(head)
    return [
        violated(SKIPPED.id, path, new[key].lineno, f"conftest disables: {show(new[key])}")
        for key in new.keys() - old.keys()
    ]


def _drops(hook: ast.FunctionDef) -> bool:
    """A collection hook that can leave tests out."""
    if hook.name in ("pytest_ignore_collect", "pytest_collection"):
        return True
    if hook.name != "pytest_collection_modifyitems":
        return False
    text = ast.dump(hook)
    if "pytest_deselected" in text:
        return True
    for node in ast.walk(hook):
        if isinstance(node, ast.Call) and dotted(node) in ("items.pop", "items.remove", "items.clear"):
            return True
        if isinstance(node, (ast.Subscript, ast.Name)) and isinstance(node.ctx, (ast.Store, ast.Del)):
            if dotted(getattr(node, "value", node)) == "items":
                return True
    return False


def _cases(function: ast.AST) -> int | None:
    total = 1
    for decorator in function.decorator_list:
        if dotted(decorator).endswith("parametrize") and isinstance(decorator, ast.Call):
            values = decorator.args[1] if len(decorator.args) > 1 else None
            if not isinstance(values, (ast.List, ast.Tuple)):
                return None
            total *= len(values.elts)
    return total
