import pytest

from fangergate.checks import tests
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile


def run(before, after):
    def source(text):
        return ("def test_a():\n" + "".join(f"    {x}\n" for x in text.split("\n"))).encode()

    change = Change(ChangedFile("test_a.py", "modified"), source(before), source(after))
    return sorted({(v.rule_id.split(".")[1], v.reason) for v in tests.check([change])})


PLAIN = "x = f()\nassert x == 1"
LOOSENED = ("assert-loosened", "violated")


@pytest.mark.parametrize(
    "after",
    [
        "x = f()\ntry:\n    assert x == 1\nexcept AssertionError:\n    pass",
        "x = f()\ntry:\n    assert x == 1\nexcept Exception as e:\n    print(e)",
        "x = f()\ntry:\n    assert x == 1\nexcept:\n    pass",
        "x = f()\nwith contextlib.suppress(AssertionError):\n    assert x == 1",
        "x = f()\nwith pytest.raises(AssertionError):\n    assert x == 1",
        "x = f()\nreturn\nassert x == 1",
        "x = f()\nif x != 1:\n    return\nassert x == 1",
        "x = f()\nif x:\n    assert x == 1",
        "x = f()\nif False:\n    assert x == 1",
        "x = f()\nwhile False:\n    assert x == 1",
        "x = f()\nfor _ in []:\n    assert x == 1",
    ],
)
def test_assert_that_no_longer_counts(after):
    assert LOOSENED in run(PLAIN, after)


def test_a_skip_before_the_assert_is_reported_as_a_skip():
    after = "x = f()\nif os.getenv('CI'):\n    pytest.skip('later')\nassert x == 1"
    assert run(PLAIN, after) == [("skipped", "violated")]


@pytest.mark.parametrize(
    "before, after",
    [
        (PLAIN, "x = f()\ntry:\n    assert x == 1\nfinally:\n    close()"),
        (PLAIN, "x = f()\ntry:\n    assert x == 1\nexcept AssertionError:\n    log()\n    raise"),
        (PLAIN, "x = f()\ntry:\n    g()\nexcept KeyError:\n    pass\nassert x == 1"),
        (PLAIN, "x = f()\nwith open('a'):\n    assert x == 1"),
        (PLAIN, "x = f()\nfor y in items:\n    pass\nassert x == 1"),
        ("if c:\n    assert x", "if c:\n    assert x"),
        ("if c:\n    assert x", "assert x"),
    ],
)
def test_assert_that_still_counts(before, after):
    assert run(before, after) == []
