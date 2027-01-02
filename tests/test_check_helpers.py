import pytest

from fangergate.checks import tests
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile


def modified(path, base, head):
    return Change(ChangedFile(path, "modified"), base.encode(), head.encode())


def found(*changes):
    return sorted({(v.file, v.rule_id.split(".")[1]) for v in tests.check(list(changes))})


TEST = "def test_a():\n    check(total())\n"
STRICT = "def check(x):\n    assert x == 90\n"
LOOSE = "def check(x):\n    assert x\n"
LOOSENED = "assert-loosened"


@pytest.mark.parametrize(
    "base, head",
    [
        (STRICT + TEST, LOOSE + TEST),
        (STRICT + TEST, "def check(x):\n    pass\n" + TEST),
        (STRICT + TEST, STRICT + "def test_a():\n    total()\n"),
        (
            "def inner(x):\n    assert x == 1\ndef check(x):\n    inner(x)\n" + TEST,
            "def inner(x):\n    assert x\ndef check(x):\n    inner(x)\n" + TEST,
        ),
        (
            "class TestA:\n    def ok(self, x):\n        assert x == 1\n"
            "    def test_a(self):\n        self.ok(f())\n",
            "class TestA:\n    def ok(self, x):\n        assert x\n"
            "    def test_a(self):\n        self.ok(f())\n",
        ),
        ("def test_a():\n    verify_total(f())\n", "def test_a():\n    f()\n"),
    ],
)
def test_helper_of_the_same_file(base, head):
    assert found(modified("tests/test_a.py", base, head)) == [("tests/test_a.py", LOOSENED)]


@pytest.mark.parametrize("path", ["tests/helpers.py", "tests/conftest.py", "test/util.py"])
def test_helper_changed_in_a_support_file(path):
    assert found(modified(path, STRICT, LOOSE)) == [(path, LOOSENED)]


def test_fixture_with_asserts_removed():
    fixture = "import pytest\n@pytest.fixture(autouse=True)\ndef clean():\n    yield\n    assert not leaks()\n"
    assert found(modified("tests/conftest.py", fixture, "import pytest\n")) == [
        ("tests/conftest.py", LOOSENED)
    ]


def test_helper_moved_to_another_file_is_not_a_loss():
    test = "from tests.helpers import check\n" + TEST
    changes = [
        modified("tests/test_a.py", STRICT + TEST, test),
        Change(ChangedFile("tests/helpers.py", "added"), head=STRICT.encode()),
    ]
    assert found(*changes) == []


def test_unchanged_helpers_and_application_code_pass():
    assert found(modified("tests/test_a.py", STRICT + TEST, STRICT + TEST + "\nx = 1\n")) == []
    assert found(modified("app/util.py", STRICT, LOOSE)) == []
