import pytest

from fangergate.checks import layers, ruleset
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile

CONTRACT = {"root": "src/shop", "layers": ["api", "service", "domain"]}
PATH = "src/shop/domain/order.py"


def run(head, base=None, path=PATH, old_path=None):
    file = ChangedFile(path, "modified" if base else "added", old_path)
    return layers.check(
        CONTRACT, [Change(file, base and base.encode(), head.encode())]
    )


@pytest.mark.parametrize(
    "line",
    [
        "import shop.api",
        "from shop.api import routes",
        "from shop import service",
        "from ..api import routes",
        "from .. import api",
        "def f():\n    import shop.service.orders",
        "importlib.import_module('shop.api')",
    ],
)
def test_importing_upwards_is_violated(line):
    assert [v.reason for v in run(line)] == ["violated"]


@pytest.mark.parametrize(
    "line",
    ["import os", "from shop.domain import money", "from . import money", "import api"],
)
def test_other_imports_pass(line):
    assert run(line) == []


def test_only_what_the_pull_request_adds_counts():
    line = "from shop.api import routes\n"
    assert run(line + "x = 1\n", base=line) == []


def test_moving_a_file_down_brings_its_imports():
    line = "from shop.service import orders\n"
    assert run(line, base=line, old_path="src/shop/api/order.py")


def test_unparsable_file_is_not_verifiable():
    assert [v.reason for v in run("def (")] == ["not_verifiable"]


def test_repository_without_a_contract_says_so():
    assert ruleset.evaluate("octo/repo", [], [], frozenset()) == ([], [layers.FORBIDDEN.id])
    assert ruleset.evaluate("augustovcs/FangerGate", [], [], frozenset()) == ([], [])
