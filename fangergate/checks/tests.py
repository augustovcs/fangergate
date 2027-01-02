"""Weakened Python tests: deleted, newly skipped or with looser asserts.

Everything here reads the syntax tree; nothing is imported or executed.
"""

import ast
import copy
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath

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

_EXACT, _PARTIAL, _VAGUE, _NOTHING = 3, 2, 1, 0
_ASSERT_CALLS = {
    _EXACT: """assertEqual assertEquals assertIs assertIsNone assertDictEqual
        assertListEqual assertTupleEqual assertSetEqual assertSequenceEqual
        assertCountEqual assertMultiLineEqual assert_called_with
        assert_called_once_with assert_awaited_with assert_awaited_once_with""",
    _VAGUE: """assertIsNotNone assertNotEqual assertIsNot assertNotIn assert_called
        assert_called_once assert_awaited assert_awaited_once""",
}
_CALL_STRENGTH = {
    name: strength for strength, names in _ASSERT_CALLS.items() for name in names.split()
}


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
        evidence = f"{new.name} is now skipped: {_show(new.skips[key])}"
        found.append(violated(SKIPPED.id, new.path, line, evidence))
    if old.cases is not None and new.cases is None:
        found.append(
            not_verifiable(DELETED.id, new.path, f"cases of {new.name} are not a literal")
        )
    elif old.cases is not None and new.cases < old.cases:
        evidence = f"{new.name} went from {old.cases} to {new.cases} cases"
        found.append(violated(DELETED.id, new.path, line, evidence))
    found += _loosened(old, new)
    return found


def _loosened(old: _Test, new: _Test) -> list[Violation]:
    before, after = _asserts(old.node), _asserts(new.node)
    same = Counter(a[0] for a in before) & Counter(a[0] for a in after)
    gone, added = _without(before, same), _without(after, same)
    gone.sort(key=lambda a: -a[1])
    added.sort(key=lambda a: -a[1])
    found = []
    for index, (_, strength, node) in enumerate(gone):
        if index >= len(added):
            evidence, line = f"{_show(node)} was removed", new.node.lineno
        elif added[index][1] < strength:
            evidence = f"{_show(node)} became {_show(added[index][2])}"
            line = added[index][2].lineno
        else:
            continue
        found.append(violated(LOOSENED.id, new.path, line, f"{new.name}: {evidence}"))
    return found


def _without(asserts: list, same: Counter) -> list:
    left = Counter(same)
    rest = []
    for item in asserts:
        if left[item[0]]:
            left[item[0]] -= 1
        else:
            rest.append(item)
    return rest


def _asserts(function: ast.AST) -> list[tuple[str, int, ast.AST]]:
    """(identity, strength, node) of every assertion inside a test."""
    found = []
    for node in ast.walk(function):
        if isinstance(node, ast.Assert):
            for part in _conjuncts(node.test):
                shown = ast.Assert(part)
                ast.copy_location(shown, node)
                found.append((ast.dump(part), _strength(part), shown))
        elif isinstance(node, ast.Call):
            name = _dotted(node).rsplit(".", 1)[-1]
            if name in ("raises", "assertRaises", "assertRaisesRegex"):
                strength = _raises_strength(name, node)
            elif name in ("assertTrue", "assertFalse") and node.args:
                strength = _strength(node.args[0])
            elif name.startswith(("assert", "assert_")):
                strength = _CALL_STRENGTH.get(name, _PARTIAL)
            else:
                continue
            found.append((ast.dump(node), strength, node))
    return found


def _conjuncts(expr: ast.expr) -> list[ast.expr]:
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        return [part for value in expr.values for part in _conjuncts(value)]
    return [expr]


def _strength(expr: ast.expr) -> int:
    match expr:
        case ast.Constant():
            return _NOTHING
        case ast.BoolOp():
            return min(_strength(value) for value in expr.values)
        case ast.Compare(left=left, ops=[op, *_], comparators=[right, *_]):
            if ast.dump(left) == ast.dump(right):
                return _NOTHING
            if any(_dotted(side).endswith("approx") for side in (left, right)):
                return _PARTIAL
            if isinstance(op, (ast.Eq, ast.Is)):
                return _EXACT
            if isinstance(op, (ast.NotEq, ast.IsNot, ast.NotIn)):
                return _VAGUE
            return _PARTIAL
        case ast.Call() if _dotted(expr) == "isinstance":
            return _PARTIAL
    return _VAGUE


def _raises_strength(name: str, call: ast.Call) -> int:
    if not call.args or _dotted(call.args[0]) in ("Exception", "BaseException"):
        return _VAGUE
    matched = name == "assertRaisesRegex" or any(k.arg == "match" for k in call.keywords)
    return _EXACT if matched else _PARTIAL


def _dotted(node: ast.AST) -> str:
    """'pytest.mark.skip' for a name, attribute or call of them; else ''."""
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _tests(path: str, module: ast.Module, origin: str) -> list[_Test]:
    found: dict[str, _Test] = {}

    def visit(body: list, prefix: str, skips: dict, plain: bool) -> None:
        skips = skips | _scope_skips(body)
        for node in body:
            if isinstance(node, ast.ClassDef):
                bases = " ".join(_dotted(base) for base in node.bases)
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
    bases = {_dotted(base) for base in node.bases}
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
        if _dotted(node).rsplit(".", 1)[-1] in ("skip", "xfail", "skipTest", "SkipTest"):
            node.args = []
    return ast.dump(node)


def _markers(node: ast.AST):
    """Skip markers anywhere inside an expression, such as pytest.param marks."""
    if _MARKER.fullmatch(_dotted(node)):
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
        if isinstance(call, ast.Call) and _dotted(call) in _SKIP_CALLS
    }


def _scope_skips(body: list) -> dict[str, ast.AST]:
    """What disables every test of a module or class."""
    found = {}
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Assign):
            names = [_dotted(target) for target in node.targets]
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
            if isinstance(node, ast.Call) and _dotted(node).endswith("add_marker"):
                found |= {_key(m): m for a in node.args for m in _markers(a)}
        return found

    old, new = disabling(base), disabling(head)
    return [
        violated(SKIPPED.id, path, new[key].lineno, f"conftest disables: {_show(new[key])}")
        for key in new.keys() - old.keys()
    ]


def _cases(function: ast.AST) -> int | None:
    total = 1
    for decorator in function.decorator_list:
        if _dotted(decorator).endswith("parametrize") and isinstance(decorator, ast.Call):
            values = decorator.args[1] if len(decorator.args) > 1 else None
            if not isinstance(values, (ast.List, ast.Tuple)):
                return None
            total *= len(values.elts)
    return total


class _HideText(ast.NodeTransformer):
    def visit_Constant(self, node: ast.Constant) -> ast.Constant:
        if isinstance(node.value, (str, bytes)) and len(node.value) > 8:
            return ast.Constant("...")
        return node

    def visit_JoinedStr(self, node: ast.JoinedStr) -> ast.Constant:
        return ast.Constant("...")


def _show(node: ast.AST) -> str:
    """Code for a report. Long strings are hidden: they may be secrets."""
    return ast.unparse(_HideText().visit(copy.deepcopy(node)))[:200]
