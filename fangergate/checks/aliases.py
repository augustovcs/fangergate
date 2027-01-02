"""Other names for skip markers, undone before the tests are compared."""

import ast
import copy

from fangergate.checks.asserts import dotted

_MARKS = ("pytest.mark", "pytest.skip", "pytest.xfail", "unittest.skip", "unittest.expectedFailure")


def _is_mark(value: ast.AST) -> bool:
    return dotted(value).startswith(_MARKS) or dotted(value) == "pytest"


def aliases(module: ast.Module) -> dict[str, ast.expr]:
    """Local name to the pytest or unittest expression it stands for."""
    found: dict[str, ast.expr] = {}
    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            for name in node.names:
                if name.name == "pytest" and name.asname:
                    found[name.asname] = ast.Name("pytest", ast.Load())
        elif isinstance(node, ast.ImportFrom) and node.module in ("pytest", "unittest"):
            for name in node.names:
                if name.name in ("mark", "skip", "skipIf", "skipUnless", "xfail"):
                    full = ast.Attribute(ast.Name(node.module, ast.Load()), name.name, ast.Load())
                    found[name.asname or name.name] = full
    for node in module.body:
        if isinstance(node, ast.Assign):
            value = _Expand(found).visit(copy.deepcopy(node.value))
            for target in node.targets:
                if isinstance(target, ast.Name) and _is_mark(value):
                    found[target.id] = value
    return found


class _Expand(ast.NodeTransformer):
    def __init__(self, names: dict[str, ast.expr]):
        self.names = names

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if not isinstance(node.ctx, ast.Load) or node.id not in self.names:
            return node
        value = copy.deepcopy(self.names[node.id])
        for part in ast.walk(value):
            ast.copy_location(part, node)
        return value


def expand(module: ast.Module, names: dict[str, ast.expr]) -> ast.Module:
    """A copy of the module with every alias written out."""
    return _Expand(names).visit(copy.deepcopy(module))
