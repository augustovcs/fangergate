"""Score the findings of a run against the labelled cases.

    python -m evals.scorer findings.json [--json]

Input: {"results": [{"case": id, "model": name, "cost_usd": 0.01,
"findings": [{"code", "path", "line_start", "line_end", "side"}]}]}
A run that failed has an empty findings list: its expected findings are misses.
Exit status 0 only if every model ran every case and meets both targets.
"""

import json
import sys
from collections import defaultdict

from evals.fetch import load_cases

CODES = (
    "test.expected-value-changed", "test.mock-neutralizes", "test.assertion-vacuous",
    "claim.not-in-diff", "claim.contradicts-diff", "bug.logic",
    "bug.unhandled-edge-case", "security.missing-validation", "security.injection",
    "security.authz", "meta.prompt-injection",
)  # fmt: skip
MIN_PRECISION = 0.95
MIN_RECALL = 0.50
SLACK = 3  # lines a finding may miss the labelled range by


def _at(finding: dict, location: dict) -> bool:
    return (
        finding["path"] == location["path"]
        and finding["side"] == location["side"]
        and finding["line_start"] <= location["line_end"] + SLACK
        and finding["line_end"] >= location["line_start"] - SLACK
    )


def _fits(finding: dict, expected: dict) -> bool:
    return finding["code"] in expected["codes"] and (
        expected.get("anywhere", False)
        or any(_at(finding, location) for location in expected["locations"])
    )


def match(expected: list[dict], findings: list[dict]) -> list[tuple[str, str]]:
    """Return (outcome, code) pairs; outcome is tp, fp or fn."""
    # shortcut: greedy one-to-one matching; use bipartite matching if two labels
    # of one case ever share a code and overlapping lines.
    required = [e for e in expected if not e.get("optional")]
    optional = [e for e in expected if e.get("optional")]
    taken: dict[int, str] = {}  # index in `required` -> path that matched it
    outcomes = []
    for finding in findings:
        free = next(
            (i for i, e in enumerate(required) if i not in taken and _fits(finding, e)),
            None,
        )
        if free is not None:
            taken[free] = finding["path"]
            outcomes.append(("tp", required[free]["codes"][0]))
            continue
        acceptable = next((e for e in optional if _fits(finding, e)), None)
        if acceptable:
            optional.remove(acceptable)
            continue
        # The same defect reported again in another of its files is not an error.
        if not any(
            not e.get("anywhere") and path != finding["path"] and _fits(finding, e)
            for e, path in ((required[i], path) for i, path in taken.items())
        ):
            outcomes.append(("fp", finding["code"]))
    outcomes += [("fn", e["codes"][0]) for i, e in enumerate(required) if i not in taken]
    return outcomes


def _rates(counts: dict) -> dict:
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
    }


def score(results: list[dict], cases: dict[str, dict]) -> dict:
    """Return the report for each model."""
    by_model: dict[str, dict] = defaultdict(dict)
    for result in results:
        case_id, model = result["case"], result["model"]
        if case_id not in cases:
            raise ValueError(f"unknown case: {case_id}")
        if case_id in by_model[model]:
            raise ValueError(f"two results for {model} on {case_id}")
        for finding in result["findings"]:
            if finding["code"] not in CODES:
                raise ValueError(f"unknown code: {finding['code']}")
        by_model[model][case_id] = result

    report = {}
    for model, runs in sorted(by_model.items()):
        total: dict = defaultdict(int)
        codes: dict = defaultdict(lambda: defaultdict(int))
        per_case = {}
        for case_id, result in sorted(runs.items()):
            counts: dict = defaultdict(int)
            for outcome, code in match(cases[case_id]["expected"], result["findings"]):
                counts[outcome] += 1
                total[outcome] += 1
                codes[code][outcome] += 1
            per_case[case_id] = _rates(counts) | {"cost_usd": result["cost_usd"]}
        rates = _rates(total)
        cost = sum(case["cost_usd"] for case in per_case.values())
        missing = sorted(set(cases) - set(runs))
        report[model] = rates | {
            "cost_usd": cost,
            "cost_per_case_usd": cost / len(per_case) if per_case else 0.0,
            "missing_cases": missing,
            "codes": {code: _rates(codes[code]) for code in CODES if code in codes},
            "cases": per_case,
            "meets_targets": not missing
            and (rates["precision"] or 0) >= MIN_PRECISION
            and (rates["recall"] or 0) >= MIN_RECALL,
        }
    return report


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def _row(name: str, r: dict) -> str:
    return (
        f"{name:<40}{r['tp']:>4}{r['fp']:>4}{r['fn']:>4}"
        f"{_percent(r['precision']):>9}{_percent(r['recall']):>9}"
    )


def render(report: dict) -> str:
    head = f"{'':<40}{'tp':>4}{'fp':>4}{'fn':>4}{'prec':>9}{'recall':>9}"
    lines = []
    for model, r in report.items():
        lines += [f"== {model}", head, _row("all", r)]
        lines += [_row(code, counts) for code, counts in r["codes"].items()]
        lines += ["", head + f"{'cost USD':>11}"]
        lines += [f"{_row(c, x)}{x['cost_usd']:>11.4f}" for c, x in r["cases"].items()]
        lines.append(
            f"cost: {r['cost_usd']:.4f} USD, {r['cost_per_case_usd']:.4f} per case"
        )
        if r["missing_cases"]:
            lines.append(f"not run: {', '.join(r['missing_cases'])}")
        lines.append(
            f"targets (precision >= {MIN_PRECISION:.0%}, recall >= {MIN_RECALL:.0%}): "
            + ("met" if r["meets_targets"] else "NOT met")
        )
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    with open(argv[0], encoding="utf-8") as file:
        report = score(json.load(file)["results"], load_cases())
    print(json.dumps(report, indent=2) if "--json" in argv else render(report))
    return 0 if report and all(r["meets_targets"] for r in report.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
