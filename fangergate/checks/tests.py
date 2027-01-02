"""Weakened Python tests: deleted, newly skipped or with looser asserts.

Everything here reads the syntax tree; nothing is imported or executed.
"""

import ast
import copy
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from fangergate.checks.aliases import aliases, expand
from fangergate.checks.asserts import (
    asserts,
    constants,
    dotted,
    functions,
    loosened,
    show,
)
from fangergate.checks.pytest_config import CONFIG_FILES, narrowed
from fangergate.checks.removed import Codebase
from fangergate.domain.rule import Change, Rule, not_verifiable, violated
from fangergate.domain.run import Violation
from fangergate.domain.trace import Trace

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
    helpers: dict = field(default_factory=dict)  # by simple name


def check(
    changes: list[Change],
    head_paths: frozenset[str] = frozenset(),
    trace: Trace | None = None,
) -> list[Violation]:
    trace = trace if trace is not None else Trace()
    found: list[Violation] = []
    before: dict[tuple[str, str], _Test] = {}
    after: dict[tuple[str, str], _Test] = {}
    support: list[tuple[str, ast.Module | None, ast.Module | None]] = []
    renamed = {c.file.path: c.file.old_path for c in changes if c.file.old_path}
    for change in changes:
        path = change.file.path
        old_path = change.file.old_path or path
        if PurePosixPath(path).name in CONFIG_FILES:
            found += _configuration(change, head_paths)
            if not change.unreadable:
                trace.note(SKIPPED.id, path, "compared the pytest settings of both versions")
            continue
        if not (_is_support(old_path) or _is_support(path)):
            continue
        if change.unreadable:
            found += _unknown(path, change.unreadable)
            continue
        try:
            base = _parse(change.base) if _is_support(old_path) else None
            head = _parse(change.head) if _is_support(path) else None
        except (SyntaxError, ValueError, RecursionError):
            found += _unknown(path, "the file could not be parsed")
            continue
        support.append((path, base, head))
        for rule in RULES:
            sides = "both versions" if base and head else "the new version" if head else "the old version"
            trace.note(rule.id, path, f"read the syntax tree of {sides}")

    # Markers may be defined in one changed file and used in another.
    shared = [
        {n: v for entry in support if entry[side] for n, v in aliases(entry[side]).items()}
        for side in (1, 2)
    ]
    for path, base, head in support:
        old_path = renamed.get(path, path)
        if base:
            base = expand(base, _visible(base, shared[0]))
        if head:
            head = expand(head, _visible(head, shared[1]))
        if base and _is_python_test(old_path):
            before |= {(path, t.name): t for t in _tests(path, base, old_path)}
        if head and _is_python_test(path):
            after |= {(path, t.name): t for t in _tests(path, head, path)}
        if PurePosixPath(path).name == "conftest.py" and head:
            found += _conftest(path, base, head)
            what = "looked for hooks, collect_ignore and skips in conftest.py"
            trace.note(SKIPPED.id, path, what)
    found += _changed_aliases(support)

    used: set[str] = set()
    for side, tests_of in ((1, before), (2, after)):
        shared: dict[str, ast.AST] = {}
        for entry in support:
            if entry[side]:
                shared |= _by_name(entry[side])
        for test in tests_of.values():
            # Its own file first, then what it imports by name from the others.
            imported = {
                alias.asname or alias.name: shared[alias.name]
                for node in ast.walk(test.module)
                if isinstance(node, ast.ImportFrom)
                for alias in node.names
                if alias.name in shared
            }
            test.helpers = imported | _by_name(test.module)
            used |= {dotted(c).rsplit(".", 1)[-1] for c in ast.walk(test.node) if isinstance(c, ast.Call)}
    found += _support(support, used, trace)

    pairs, deleted = _pair(before, after)
    code = Codebase(changes, head_paths)
    for old, new in pairs:
        where = f"{new.name}, lines {new.node.lineno}-{new.node.end_lineno}"
        trace.note(DELETED.id, new.path, f"{where}: still present")
        trace.note(SKIPPED.id, new.path, f"{where}: compared skip markers and skip calls")
    for test in deleted:
        trace.note(
            DELETED.id, test.path,
            f"{test.name}, old lines {test.node.lineno}-{test.node.end_lineno}: "
            "gone, checked whether the code it used is gone too",
        )  # fmt: skip
        if test.plain and code.removed(test.node, test.module, test.origin, test.method):
            continue  # removed together with the code it tested
        found.append(
            Violation(
                DELETED.id, test.path, test.node.lineno, "violated",
                f"{test.name} was removed", "old",
            )  # fmt: skip
        )
    for old, new in pairs:
        found += _compare(old, new, trace)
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


def _visible(module: ast.Module, shared: dict) -> dict[str, ast.expr]:
    """The module's own aliases and the ones it imports from changed files."""
    imported = {
        name.asname or name.name: shared[name.name]
        for node in ast.walk(module)
        if isinstance(node, ast.ImportFrom)
        for name in node.names
        if name.name in shared
    }
    return imported | aliases(module)


def _changed_aliases(support: list) -> list[Violation]:
    """A shared marker that now skips: the tests using it did not change."""
    found = []
    for path, base, head in support:
        if not (base and head) or _is_python_test(path):
            continue
        old, new = aliases(base), aliases(head)
        for name in old.keys() & new.keys():
            before, after = old[name], new[name]
            if _MARKER.fullmatch(dotted(after)) and ast.dump(before) != ast.dump(after):
                evidence = f"the marker {name} became {show(after)}"
                found.append(violated(SKIPPED.id, path, after.lineno, evidence))
    return found


def _from_unread_file(test: _Test) -> dict[str, str]:
    """Decorators imported from test code the pull request did not change."""
    imported = {
        name.asname or name.name
        for node in ast.walk(test.module)
        if isinstance(node, ast.ImportFrom)
        and (node.level or (node.module or "").split(".")[0] in ("tests", "test", "conftest"))
        for name in node.names
    }
    return {
        ast.dump(d): dotted(d)
        for d in test.node.decorator_list
        if dotted(d).split(".")[0] in imported
    }


def _by_name(module: ast.Module) -> dict[str, ast.AST]:
    return {name.rsplit("::", 1)[-1]: node for name, node in functions(module).items()}


def _is_support(path: str) -> bool:
    """A test file, or code that only tests use."""
    parts = PurePosixPath(path).parts
    return path.endswith(".py") and (
        _is_python_test(path) or bool({"tests", "test"} & set(parts[:-1]))
    )


def _support(support: list, used: set[str], trace: Trace) -> list[Violation]:
    """Helpers and fixtures no changed test calls: compared on their own."""
    heads = {
        name: (node, head)
        for _, _, head in support
        if head
        for name, node in functions(head).items()
    }
    found = []
    for path, base, head in support:
        if base is None:
            continue
        mine = functions(head) if head else {}
        for name, node in functions(base).items():
            short = name.rsplit("::", 1)[-1]
            new, module = (mine[name], head) if name in mine else heads.get(name, (None, None))
            fixture = any(dotted(d).endswith("fixture") for d in node.decorator_list)
            if short in used or (new is None and not fixture):
                continue
            before = asserts(node, constants(base), _by_name(base))
            after = asserts(new, constants(module), _by_name(module)) if new else []
            if before or after:
                what = f"{short}: {len(before)} asserts before, {len(after)} after"
                trace.note(LOOSENED.id, path, what)
            for reason, evidence, line in loosened(before, after):
                where = line or (new.lineno if new else 0)
                found.append(
                    Violation(LOOSENED.id, path, where, reason, f"{short}: {evidence}")
                )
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


def _compare(old: _Test, new: _Test, trace: Trace) -> list[Violation]:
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
    for key in _from_unread_file(new).keys() - _from_unread_file(old).keys():
        name = _from_unread_file(new)[key]
        why = f"{new.name}: @{name} comes from a file that was not read and may skip"
        found.append(not_verifiable(SKIPPED.id, new.path, why))
    before = asserts(old.node, constants(old.module), old.helpers)
    after = asserts(new.node, constants(new.module), new.helpers)
    trace.note(
        LOOSENED.id, new.path,
        f"{new.name}, lines {line}-{new.node.end_lineno}: "
        f"{len(before)} asserts before, {len(after)} after",
    )  # fmt: skip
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
                    own = {k + _behind(v, module): v for k, v in own.items()}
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


def _call_skips(node: ast.AST, guards: str = "") -> dict[str, ast.AST]:
    """Calls that skip, each identified together with the conditions above it."""
    found = {}
    if isinstance(node, ast.Call) and dotted(node) in _SKIP_CALLS:
        found[_key(node) + guards] = node
    for field_name, value in ast.iter_fields(node):
        inner = guards
        if isinstance(node, ast.If) and field_name in ("body", "orelse"):
            inner = f"{guards}|{field_name} {ast.dump(node.test)}"
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ast.AST):
                found |= _call_skips(child, inner)
    return found


def _behind(node: ast.AST, module: ast.Module) -> str:
    """The module-level values and functions a skip's condition refers to."""
    defined = dict(constants(module))
    defined |= {n.name: n for n in module.body if isinstance(n, ast.FunctionDef)}
    names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    return "".join(ast.dump(defined[name]) for name in sorted(names & defined.keys()))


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
