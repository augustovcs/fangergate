import pytest

from fangergate.checks import tests
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile

PATH = "tests/test_a.py"


def modified(base, head, path=PATH):
    return Change(ChangedFile(path, "modified"), base.encode(), head.encode())


def skipped(*changes):
    return [v.reason for v in tests.check(list(changes)) if v.rule_id == "tests.skipped"]


TEST = "def test_a():\n    assert x\n"


@pytest.mark.parametrize(
    "prelude, decorator",
    [
        ("import pytest\nslow = pytest.mark.skip(reason='x')\n", "@slow\n"),
        ("import pytest as pt\n", "@pt.mark.skip\n"),
        ("from pytest import mark\n", "@mark.skip\n"),
        ("from pytest import mark as m\n", "@m.skipif(True, reason='x')\n"),
        ("from unittest import skip as later\n", "@later('x')\n"),
        ("import pytest\nm = pytest.mark\noff = m.skip\n", "@off\n"),
    ],
)
def test_aliased_marker(prelude, decorator):
    assert skipped(modified(prelude + TEST, prelude + decorator + TEST)) == ["violated"]


@pytest.mark.parametrize(
    "base, head",
    [
        # the constant, the function and the alias behind the condition changed
        ("SLOW = False\n@pytest.mark.skipif(SLOW)\n", "SLOW = True\n@pytest.mark.skipif(SLOW)\n"),
        (
            "def ci():\n    return False\n@pytest.mark.skipif(ci())\n",
            "def ci():\n    return True\n@pytest.mark.skipif(ci())\n",
        ),
        (
            "slow = pytest.mark.skipif(False)\n@slow\n",
            "slow = pytest.mark.skipif(True)\n@slow\n",
        ),
    ],
)
def test_changed_condition_behind_a_name(base, head):
    assert skipped(modified("import pytest\n" + base + TEST, "import pytest\n" + head + TEST)) == ["violated"]


def test_changed_if_around_a_skip():
    body = "import pytest\ndef test_a():\n    if {}:\n        pytest.skip('x')\n    assert x\n"
    assert skipped(modified(body.format("sys.platform == 'win32'"), body.format("True"))) == ["violated"]


def test_alias_changed_in_a_support_file():
    markers = modified(
        "import pytest\nslow = pytest.mark.skipif(False)\n",
        "import pytest\nslow = pytest.mark.skipif(True)\n",
        "tests/markers.py",
    )
    assert skipped(markers) == ["violated"]


def test_alias_imported_from_a_changed_file():
    head = "from tests.markers import slow\n@slow\n" + TEST
    markers = Change(
        ChangedFile("tests/markers.py", "added"),
        head=b"import pytest\nslow = pytest.mark.skip\n",
    )
    assert "violated" in skipped(modified(TEST, head), markers)


@pytest.mark.parametrize(
    "line", ["from tests.markers import slow\n", "from .markers import slow\n"]
)
def test_marker_from_an_unread_file_is_not_verifiable(line):
    assert skipped(modified(line + TEST, line + "@slow\n" + TEST)) == ["not_verifiable"]


def test_third_party_decorators_pass():
    head = "from freezegun import freeze_time\n@freeze_time('2020-01-01')\n" + TEST
    assert skipped(modified(TEST, head)) == []
