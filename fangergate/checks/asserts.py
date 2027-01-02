"""Assertions of a Python function and whether a change made them weaker."""

import ast
import copy
from collections import Counter
from dataclasses import dataclass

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
class Assertion:
    shape: str  # what is checked, tolerances apart
    tolerance: tuple  # looseness values; a str when it cannot be computed
    strength: int
    node: ast.AST


def constants(module: ast.Module) -> dict[str, ast.expr]:
    return {
        target.id: node.value
        for node in module.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def asserts(function: ast.AST, names: dict[str, ast.expr]) -> list[Assertion]:
    """Every assertion inside a function."""
    found = []

    def add(node: ast.AST, strength: int, shown: ast.AST) -> None:
        shape, tolerance = _split_tolerance(node, names)
        found.append(Assertion(shape, tolerance, strength, shown))

    for node in ast.walk(function):
        if isinstance(node, ast.Assert):
            for part in _conjuncts(node.test):
                shown = ast.Assert(part)
                ast.copy_location(shown, node)
                add(part, _strength(part), shown)
        elif isinstance(node, ast.Call):
            name = dotted(node).rsplit(".", 1)[-1]
            if name in ("raises", "assertRaises", "assertRaisesRegex"):
                strength = _raises_strength(name, node)
            elif name in ("assertTrue", "assertFalse") and node.args:
                strength = _strength(node.args[0])
            elif name.startswith(("assert", "assert_")):
                strength = _CALL_STRENGTH.get(name, _PARTIAL)
            else:
                continue
            add(node, strength, node)
    return found


def loosened(
    before: list[Assertion], after: list[Assertion]
) -> list[tuple[str, str, int]]:
    """(reason, evidence, line) for each assertion made weaker; line 0 if gone."""

    def identity(a: Assertion) -> tuple:
        return a.shape, a.tolerance

    same = Counter(map(identity, before)) & Counter(map(identity, after))
    gone, added = _without(before, same, identity), _without(after, same, identity)
    found, left = [], []
    for old in gone:
        new = next((a for a in added if a.shape == old.shape), None)
        if new is None:
            left.append(old)
            continue
        added.remove(new)
        looser = _compare_tolerance(old.tolerance, new.tolerance)
        if looser:
            evidence = f"{show(old.node)} became {show(new.node)}"
            found.append((looser, evidence, new.node.lineno))
    left.sort(key=lambda a: -a.strength)
    added.sort(key=lambda a: -a.strength)
    for index, old in enumerate(left):
        if index >= len(added):
            found.append(("violated", f"{show(old.node)} was removed", 0))
        elif added[index].strength < old.strength:
            new = added[index]
            evidence = f"{show(old.node)} became {show(new.node)}"
            found.append(("violated", evidence, new.node.lineno))
    return found


def _without(items: list, same: Counter, identity) -> list:
    remaining = Counter(same)
    rest = []
    for item in items:
        if remaining[identity(item)]:
            remaining[identity(item)] -= 1
        else:
            rest.append(item)
    return rest


def _compare_tolerance(old: tuple, new: tuple) -> str:
    """'violated' when wider, 'not_verifiable' when it cannot be told, else ''."""
    unknown = len(old) != len(new)
    for before, after in zip(old, new):
        if isinstance(before, float) and isinstance(after, float):
            if after > before:
                return "violated"
        elif before != after:
            unknown = True
    return "not_verifiable" if unknown else ""


def _number(node: ast.expr | None, names: dict, default: float, seen=()) -> float | str:
    match node:
        case None:
            return default
        case ast.Constant(value=int() | float() as value):
            return float(value)
        case ast.Name(id=name) if name in names and name not in seen:
            return _number(names[name], names, default, (*seen, name))
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            value = _number(operand, names, default, seen)
            return -value if isinstance(value, float) else value
        case ast.BinOp(left=left, op=ast.Mult() | ast.Div() as op, right=right):
            a = _number(left, names, default, seen)
            b = _number(right, names, default, seen)
            if isinstance(a, float) and isinstance(b, float) and (b or not isinstance(op, ast.Div)):
                return a * b if isinstance(op, ast.Mult) else a / b
    return ast.dump(node)


# function -> (parameter, position, default) of each of its tolerances
_TOLERANCES = {
    "math.isclose": (("rel_tol", None, 1e-9), ("abs_tol", None, 0.0)),
    "numpy.isclose": (("rtol", 2, 1e-5), ("atol", 3, 1e-8)),
    "allclose": (("rtol", 2, 1e-5), ("atol", 3, 1e-8)),
    "assert_allclose": (("rtol", 2, 1e-7), ("atol", 3, 0.0)),
}


def _take(call: ast.Call, name: str, position: int | None) -> ast.expr | None:
    """Remove an argument from the call and return it."""
    for keyword in call.keywords:
        if keyword.arg == name:
            call.keywords.remove(keyword)
            return keyword.value
    if position is not None and len(call.args) > position:
        value, call.args[position] = call.args[position], ast.Constant(None)
        return value
    return None


def _call_tolerance(call: ast.Call, names: dict) -> list:
    full = dotted(call)
    name = full.rsplit(".", 1)[-1]
    if name == "isclose":
        name = "numpy.isclose" if full.startswith(("np.", "numpy.")) else "math.isclose"
    if name == "approx":
        rel, absolute = _take(call, "rel", 1), _take(call, "abs", 2)
        # pytest drops the relative tolerance when only the absolute one is given.
        unset = 0.0 if absolute is not None else 1e-6
        values = [_number(rel, names, unset), _number(absolute, names, 1e-12)]
    elif name in _TOLERANCES:
        values = [
            _number(_take(call, parameter, position), names, default)
            for parameter, position, default in _TOLERANCES[name]
        ]
    elif name in ("assertAlmostEqual", "assertNotAlmostEqual"):
        places, delta = _take(call, "places", 2), _take(call, "delta", None)
        if delta is not None:
            values = [_number(delta, names, 0.0)]
        else:
            digits = _number(places, names, 7.0)
            values = [0.5 * 10**-digits if isinstance(digits, float) else digits]
    elif name in ("assert_almost_equal", "assert_array_almost_equal"):
        digits = _number(_take(call, "decimal", 2), names, 7.0 if "array" not in name else 6.0)
        values = [1.5 * 10**-digits if isinstance(digits, float) else digits]
    else:
        return []
    call.args = [a for a in call.args if getattr(a, "value", 0) is not None]
    return values


def _split_tolerance(node: ast.AST, names: dict) -> tuple[str, tuple]:
    """The assertion without its tolerances, and the tolerances."""
    node = copy.deepcopy(node)
    values: list = []
    for part in list(ast.walk(node)):
        if isinstance(part, ast.Call):
            values += _call_tolerance(part, names)
        elif isinstance(part, ast.Compare) and len(part.ops) == 1:
            left, op, right = part.left, part.ops[0], part.comparators[0]
            if isinstance(op, (ast.Lt, ast.LtE)) and dotted(left) == "abs":
                values.append(_number(right, names, 0.0))
                part.comparators = [ast.Constant("bound")]
            elif isinstance(op, (ast.Gt, ast.GtE)) and dotted(right) == "abs":
                values.append(_number(left, names, 0.0))
                part.left = ast.Constant("bound")
    return ast.dump(node), tuple(values)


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
            if any(dotted(side).endswith("approx") for side in (left, right)):
                return _PARTIAL
            if isinstance(op, (ast.Eq, ast.Is)):
                return _EXACT
            if isinstance(op, (ast.NotEq, ast.IsNot, ast.NotIn)):
                return _VAGUE
            return _PARTIAL
        case ast.Call() if dotted(expr) == "isinstance":
            return _PARTIAL
    return _VAGUE


def _raises_strength(name: str, call: ast.Call) -> int:
    if not call.args or dotted(call.args[0]) in ("Exception", "BaseException"):
        return _VAGUE
    matched = name == "assertRaisesRegex" or any(k.arg == "match" for k in call.keywords)
    return _EXACT if matched else _PARTIAL


def dotted(node: ast.AST) -> str:
    """'pytest.mark.skip' for a name, attribute or call of them; else ''."""
    if isinstance(node, ast.Call):
        return dotted(node.func)
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


class _HideText(ast.NodeTransformer):
    def visit_Constant(self, node: ast.Constant) -> ast.Constant:
        if isinstance(node.value, (str, bytes)) and len(node.value) > 8:
            return ast.Constant("...")
        return node

    def visit_JoinedStr(self, node: ast.JoinedStr) -> ast.Constant:
        return ast.Constant("...")


def show(node: ast.AST) -> str:
    """Code for a report. Long strings are hidden: they may be secrets."""
    return ast.unparse(_HideText().visit(copy.deepcopy(node)))[:200]
