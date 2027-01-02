import pytest

from fangergate.checks import tests
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile

PATH = "tests/test_order.py"


def run(base: str | None, head: str | None, path=PATH, old_path=None):
    change = "added" if base is None else "deleted" if head is None else "modified"
    file = ChangedFile(path, change, old_path)
    return tests.check(
        [Change(file, base and base.encode(), head and head.encode())]
    )


def rules(found):
    return sorted({(v.rule_id.split(".")[1], v.reason) for v in found})


def body(*lines):
    return "def test_total():\n" + "".join(f"    {line}\n" for line in lines)


DELETED = [("deleted", "violated")]
SKIPPED = [("skipped", "violated")]
LOOSENED = [("assert-loosened", "violated")]


@pytest.mark.parametrize(
    "base, head",
    [
        (body("assert total == 90"), ""),
        (body("assert a"), "def test_other():\n    assert b\n"),
        (body("assert a"), body("assert a") + "test_total = None\n"),
        ("class TestA:\n def test_a(self): assert x\n", "class TestA:\n pass\n"),
    ],
)
def test_deleted_test(base, head):
    assert rules(run(base, head)) == DELETED


def test_deleted_file_and_fewer_cases():
    assert rules(run(body("assert a"), None)) == DELETED
    case = "@pytest.mark.parametrize('n', {})\ndef test_a(n):\n    assert n\n"
    assert rules(run(case.format("[1, 2]"), case.format("[1]"))) == DELETED


def test_moved_or_renamed_is_not_deleted():
    source = body("assert total == 90").encode()
    changes = [
        Change(ChangedFile("test_a.py", "deleted"), base=source),
        Change(ChangedFile("test_b.py", "added"), head=source),
    ]
    assert tests.check(changes) == []
    assert run(body("assert x == 1"), "def test_renamed():\n    assert x == 1\n") == []


def test_renaming_the_file_out_of_collection_deletes_its_tests():
    found = run(body("assert a"), body("assert a"), "tests/order.py", PATH)
    assert rules(found) == DELETED


@pytest.mark.parametrize(
    "head",
    [
        "@pytest.mark.skip\n" + body("assert a"),
        "@pytest.mark.skipif(True, reason='x')\n" + body("assert a"),
        "@pytest.mark.xfail\n" + body("assert a"),
        "@unittest.skip('x')\n" + body("assert a"),
        "pytestmark = pytest.mark.skip\n" + body("assert a"),
        "pytest.skip(allow_module_level=True)\n" + body("assert a"),
        "__test__ = False\n" + body("assert a"),
        body("pytest.skip('later')", "assert a"),
        body("self.skipTest('later')", "assert a"),
    ],
)
def test_newly_skipped(head):
    assert rules(run(body("assert a"), head)) == SKIPPED


def test_an_existing_skip_with_a_new_reason_is_not_new():
    marker = "@pytest.mark.skip(reason='{}')\n" + body("assert a")
    assert run(marker.format("one"), marker.format("two")) == []
    assert run(body("query.skip(1)", "assert a"), body("query.skip(2)", "assert a")) == []


@pytest.mark.parametrize(
    "line", ["collect_ignore = ['test_order.py']", "pytest.skip('no')"]
)
def test_conftest_disabling_tests(line):
    assert rules(run("", line, "tests/conftest.py")) == SKIPPED


@pytest.mark.parametrize(
    "before, after",
    [
        ("assert total == 90", "assert total > 0"),
        ("assert total == 90", "assert total"),
        ("assert total == 90", "assert total == total"),
        ("assert total == 90", "assert total == 90 or True"),
        ("assert total == 90", "pass"),
        ("assert a == 1 and b == 2", "assert a == 1"),
        ("self.assertEqual(total, 90)", "self.assertTrue(total)"),
        ("with pytest.raises(ValueError): f()", "with pytest.raises(Exception): f()"),
        ("with pytest.raises(KeyError, match='a'): f()", "with pytest.raises(KeyError): f()"),
    ],
)
def test_loosened_assert(before, after):
    assert rules(run(body(before), body(after))) == LOOSENED


@pytest.mark.parametrize(
    "before, after",
    [
        ("assert total > 0", "assert total == 90"),
        ("assert a\n    assert b == 1", "assert b == 1\n    assert a"),
        ("assert a == 1", "assert a == 2"),
    ],
)
def test_not_loosened(before, after):
    assert run(body(before), body(after)) == []


def test_evidence_shows_the_change_and_hides_long_strings():
    found = run(body("assert total == 90"), body("assert total > 0"))
    assert found[0].evidence == "test_total: assert total == 90 became assert total > 0"
    assert found[0].line == 2
    found = run(body("assert key == 'a-long-private-value'"), body("assert key"))
    assert "private" not in found[0].evidence


@pytest.mark.parametrize(
    "base, head, path",
    [
        (body("assert a"), "def test_total(:", PATH),
    ],
)
def test_what_cannot_be_read_is_not_verifiable(base, head, path):
    found = run(base, head, path)
    assert len(found) == 3 and {v.reason for v in found} == {"not_verifiable"}


@pytest.mark.parametrize(
    "path", ["src/order.test.ts", "order_test.go", "OrderTest.java"]
)
def test_other_languages_are_left_alone(path):
    assert run("it('a')", "it.skip('a')", path) == []
    assert run("it('a')", None, path) == []


def test_unreadable_test_file_is_not_verifiable():
    change = Change(ChangedFile(PATH, "modified"), unreadable="symbolic link")
    assert {v.reason for v in tests.check([change])} == {"not_verifiable"}
