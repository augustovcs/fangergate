import pytest

from fangergate.checks import tests
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile

TREE = frozenset({"tests/test_a.py", "tests/slow/test_b.py", "pkg/c_test.py"})


def run(head, base="", name="pytest.ini", tree=TREE):
    file = ChangedFile(name, "modified" if base else "added")
    change = Change(file, base.encode() or None, head.encode())
    return [(v.rule_id, v.reason) for v in tests.check([change], tree)]


SKIPPED = [("tests.skipped", "violated")]


def ini(*lines, section="pytest"):
    return f"[{section}]\n" + "".join(f"{line}\n" for line in lines)


@pytest.mark.parametrize(
    "head, name",
    [
        (ini("testpaths = tests"), "pytest.ini"),
        (ini("python_files = test_*.py"), "pytest.ini"),
        (ini("norecursedirs = slow"), "tox.ini"),
        (ini("addopts = --ignore=tests/slow", section="tool:pytest"), "setup.cfg"),
        (ini("addopts = --deselect tests/test_a.py::test_x"), "pytest.ini"),
        (ini("addopts = -k 'not slow'"), "pytest.ini"),
        (ini("addopts = -m unit"), "pytest.ini"),
        (ini("addopts = --collect-only"), "pytest.ini"),
        (ini("addopts = tests/test_a.py"), "pytest.ini"),
        (ini("python_functions = check_"), "pytest.ini"),
        (ini("python_classes = Check"), "pytest.ini"),
        ('[tool.pytest.ini_options]\ntestpaths = ["tests/slow"]\n', "pyproject.toml"),
    ],
)
def test_narrowing_the_collection(head, name):
    assert run(head, name=name) == SKIPPED


@pytest.mark.parametrize(
    "head, base",
    [
        (ini("addopts = -q -x --strict-markers"), ""),
        (ini("python_functions = test"), ini("python_functions = test_")),
        (ini("testpaths = tests pkg"), ""),
        (ini("testpaths = ."), ini("testpaths = tests")),
        (ini("addopts = -k fast -q"), ini("addopts = -k fast")),
    ],
)
def test_harmless_configuration_passes(head, base):
    assert run(head, base) == []


def test_other_sections_of_pyproject_do_not_matter():
    assert run('[project]\nname = "x"\n', '[project]\nname = "y"\n', "pyproject.toml") == []


def test_unparsable_configuration_is_not_verifiable():
    assert run("[tool.pytest\n", name="pyproject.toml") == [
        ("tests.skipped", "not_verifiable")
    ]


@pytest.mark.parametrize(
    "hook",
    [
        "def pytest_ignore_collect(collection_path, config):\n    return True\n",
        "def pytest_collection_modifyitems(items):\n    items[:] = items[:1]\n",
        "def pytest_collection_modifyitems(items):\n    items.pop()\n",
    ],
)
def test_collection_hooks_in_conftest(hook):
    assert run(hook, "import os\n", "tests/conftest.py") == SKIPPED
