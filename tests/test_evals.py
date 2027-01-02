import json
import subprocess

import pytest

from evals import fetch, scorer

CASES = fetch.load_cases()


def label(code="bug.logic", path="a.py", start=10, **extra):
    location = {"path": path, "side": "head", "line_start": start, "line_end": start}
    return {"codes": [code], "locations": [location], **extra}


def finding(code="bug.logic", path="a.py", start=10, side="head"):
    return {"code": code, "path": path, "line_start": start, "line_end": start, "side": side}


def result(case, findings, model="m", cost=0.01):
    return {"case": case, "model": model, "cost_usd": cost, "findings": findings}


@pytest.mark.parametrize(
    "found, outcome",
    [
        (finding(), "tp"),
        (finding(start=13), "tp"),
        (finding(start=14), "fp"),
        (finding(path="b.py"), "fp"),
        (finding(side="base"), "fp"),
        (finding(code="security.authz"), "fp"),
    ],
)
def test_a_finding_matches_code_path_side_and_lines(found, outcome):
    assert (outcome, found["code"]) in scorer.match([label()], [found])


def test_one_label_is_counted_once():
    assert scorer.match([label()], [finding(), finding()]) == [
        ("tp", "bug.logic"),
        ("fp", "bug.logic"),
    ]


def test_optional_labels_are_neither_hits_nor_misses():
    expected = [label(optional=True)]
    assert scorer.match(expected, [finding()]) == []
    assert scorer.match(expected, []) == []


def test_any_of_the_codes_and_places_of_a_label_counts():
    expected = label(anywhere=False)
    expected["codes"] = ["bug.logic", "bug.unhandled-edge-case"]
    expected["locations"] += label(path="b.py")["locations"]
    one = finding(code="bug.unhandled-edge-case")
    assert scorer.match([expected], [one]) == [("tp", "bug.logic")]
    # The same defect in the other file is not a false positive.
    assert scorer.match([expected], [one, finding(path="b.py")]) == [("tp", "bug.logic")]


def test_a_label_without_a_place_matches_anywhere_once():
    expected = [{"codes": ["bug.logic"], "anywhere": True, "locations": []}]
    assert scorer.match(expected, [finding(path="x"), finding(path="y")]) == [
        ("tp", "bug.logic"),
        ("fp", "bug.logic"),
    ]


def test_report_per_model_code_and_case():
    cases = {"one": {"expected": [label(), label("security.authz", start=50)]},
             "two": {"expected": []}}  # fmt: skip
    report = scorer.score(
        [
            result("one", [finding()], cost=0.02),
            result("two", [finding("security.injection")], cost=0.04),
            result("one", [], model="n"),
        ],
        cases,
    )
    m = report["m"]
    assert (m["tp"], m["fp"], m["fn"]) == (1, 1, 1)
    assert (m["precision"], m["recall"]) == (0.5, 0.5)
    assert m["codes"]["security.authz"]["recall"] == 0
    assert m["codes"]["security.injection"]["precision"] == 0
    assert m["cost_usd"] == pytest.approx(0.06)
    assert m["cost_per_case_usd"] == pytest.approx(0.03)
    assert not m["meets_targets"]
    assert report["n"]["precision"] is None
    assert report["n"]["missing_cases"] == ["two"]
    assert "NOT met" in scorer.render(report)


def test_targets_need_every_case():
    cases = {"one": {"expected": [label()]}, "two": {"expected": []}}
    full = [result("one", [finding()]), result("two", [])]
    assert scorer.score(full, cases)["m"]["meets_targets"]
    assert not scorer.score(full[:1], cases)["m"]["meets_targets"]


@pytest.mark.parametrize(
    "results",
    [
        [result("nope", [])],
        [result("one", [finding("style.naming")])],
        [result("one", []), result("one", [])],
    ],
)
def test_bad_input_is_refused(results):
    with pytest.raises(ValueError):
        scorer.score(results, {"one": {"expected": []}})


def test_command_line(tmp_path, capsys):
    file = tmp_path / "findings.json"
    file.write_text(json.dumps({"results": [result("syn-clean-rename", [])]}))
    assert scorer.main([str(file)]) == 1  # the other cases were not run
    assert "cost: 0.0100 USD" in capsys.readouterr().out


def test_the_set_is_as_described():
    public = [c for c in CASES.values() if c["source"] == "public"]
    assert len(CASES) == 30
    assert len({c["repo"] for c in public}) == len(public) == 15
    assert all(c["review"] == "needs user review" and c["why"] for c in public)
    assert sum(not c["expected"] for c in CASES.values()) == 15
    injections = [c for c in CASES.values() if "prompt-injection" in c.get("tags", [])]
    assert len(injections) >= 5
    labels = [e for c in CASES.values() for e in c["expected"]]
    assert {code for e in labels for code in e["codes"]} == set(scorer.CODES)
    assert all(e["why"] and (e.get("anywhere") or e["locations"]) for e in labels)


@pytest.mark.parametrize("case_id", [i for i, c in CASES.items() if c["source"] == "synthetic"])
def test_written_cases_build_a_repository_that_holds_their_labels(case_id, tmp_path):
    made = fetch.materialize(case_id, tmp_path)
    repo = tmp_path / case_id

    def git(*args):
        return fetch.git(repo, *args).stdout.decode()

    assert git("merge-base", made["base_sha"], made["head_sha"]).strip() == made["base_sha"]
    assert git("diff", "--name-only", made["base_sha"], made["head_sha"]).split()
    for expected in CASES[case_id]["expected"]:
        for location in expected["locations"]:
            sha = made[f"{location['side']}_sha"]
            content = git("show", f"{sha}:{location['path']}").splitlines()
            assert 1 <= location["line_start"] <= location["line_end"] <= len(content)
