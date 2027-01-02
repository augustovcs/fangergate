import pytest

from fangergate.checks import tests
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile


def run(before, after, head_of_file=("", "")):
    base, head = (
        f"{prelude}\ndef test_a():\n    {line}\n".encode()
        for prelude, line in zip(head_of_file, (before, after))
    )
    change = Change(ChangedFile("test_a.py", "modified"), base, head)
    return [v.reason for v in tests.check([change])]


@pytest.mark.parametrize(
    "before, after",
    [
        ("assert x == approx(90)", "assert x == approx(90, rel=0.5)"),
        ("assert x == approx(90, abs=0.1)", "assert x == approx(90, abs=50)"),
        ("assert x == pytest.approx(90, 0.01)", "assert x == pytest.approx(90, 0.9)"),
        ("assert x == approx(90, abs=0.1)", "assert x == approx(90)" if False else "assert x == approx(90, rel=0.1)"),
        ("assert math.isclose(x, 90)", "assert math.isclose(x, 90, rel_tol=0.5)"),
        ("assert np.allclose(x, y)", "assert np.allclose(x, y, atol=10)"),
        ("np.testing.assert_allclose(x, y, rtol=1e-7)", "np.testing.assert_allclose(x, y, rtol=1)"),
        ("self.assertAlmostEqual(x, 90)", "self.assertAlmostEqual(x, 90, places=0)"),
        ("self.assertAlmostEqual(x, 90, delta=0.1)", "self.assertAlmostEqual(x, 90, delta=100)"),
        ("assert abs(x - 90) < 0.01", "assert abs(x - 90) < 100"),
        ("assert 0.01 >= abs(x - 90)", "assert 100 >= abs(x - 90)"),
    ],
)
def test_wider_tolerance(before, after):
    assert run(before, after) == ["violated"]


@pytest.mark.parametrize(
    "before, after",
    [
        ("assert x == approx(90, rel=0.5)", "assert x == approx(90, rel=0.01)"),
        ("assert x == approx(90, rel=0.5)", "assert x == approx(90)"),
        ("assert abs(x - 90) < 1", "assert abs(x - 90) < 0.5"),
        ("self.assertAlmostEqual(x, 90, places=2)", "self.assertAlmostEqual(x, 90, places=4)"),
    ],
)
def test_tighter_tolerance_passes(before, after):
    assert run(before, after) == []


def test_tolerance_named_by_a_module_constant():
    line = "assert x == approx(90, rel=TOL)"
    assert run(line, line, ("TOL = 0.01", "TOL = 0.9")) == ["violated"]


def test_tolerance_that_cannot_be_compared_is_not_verifiable():
    assert run("assert x == approx(90, rel=a())", "assert x == approx(90, rel=b())") == [
        "not_verifiable"
    ]
