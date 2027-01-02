"""The three passes over eval cases, through the provider or by hand.

    python -m evals.fetch <dir> [case-id ...] > cases.jsonl
    python -m fangergate.service.llm run cases.jsonl > findings.json   # evals.scorer reads it

`run` uses the configured provider, with its cost caps, and reports each case's
cost. The other commands run the passes outside it, one case (--case ID) at a time:

    python -m fangergate.service.llm dump case.json [--chunk N]
    python -m fangergate.service.llm validate case.json finder.json
    python -m fangergate.service.llm dump case.json --pass refuter --findings finder.json
    python -m fangergate.service.llm dump case.json --pass judge --findings finder.json --refutations refuter.json
    python -m fangergate.service.llm validate case.json judge.json --pass judge --findings finder.json

The case file is what evals.fetch prints, a JSON object per line with case, repo_dir,
base_sha, head_sha, description and commits. `dump` prints the instructions, the data and the schema of the answer;
an answer file holds that JSON only. Validating the judge prints the findings that
survive, which is what the scorer reads. A finder with no findings ends the chunk.
"""

import argparse
import json
import sys
import uuid
from pathlib import Path

from fangergate.domain.rule import Change
from fangergate.service import ledger, workspace
from fangergate.service.context import RepoTools, build_context
from fangergate.service.llm import check, engine, prompts, schema

PASSES = {
    "finder": schema.REPORT_FINDINGS,
    "refuter": schema.REPORT_REFUTATIONS,
    "judge": schema.REPORT_JUDGEMENT,
}
_VERDICT = {"refuter": "refuted", "judge": "supported"}


def read_cases(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8-sig")
    try:
        return [json.loads(text)]
    except ValueError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]


def run(cases: list[dict], force: bool) -> dict:
    """The results file of evals.scorer. A case that did not finish has no findings."""
    results = []
    for case in cases:
        name, repo_dir = case.get("case", ""), case["repo_dir"]
        base, head = case["base_sha"], case["head_sha"]
        run_id = f"eval-{name}-{uuid.uuid4().hex}"
        ledger.bind(run_id, f"eval/{name}")
        _, changes = load(case)
        outcome = check(
            changes,
            lambda: (case["description"], case["commits"]),
            head,
            set(),
            build=lambda description, commits: (
                build_context(repo_dir, base, head, description, commits, ""),
                RepoTools(repo_dir, base, head),
            ),
            read=lambda path: workspace.read_file(repo_dir, "", head, path),
            force=force,
        )
        if outcome.disabled:
            raise SystemExit("the provider is off: nothing to measure")
        results.append(
            {
                "case": name,
                "model": outcome.model,
                "cost_usd": ledger.run_cost(run_id),
                "findings": [f.__dict__ for f in outcome.findings],
                "failure": outcome.failure,
            }
        )
        print(f"{name}: {outcome.outcome}", file=sys.stderr)
    return {"results": results}


def load(case: dict) -> tuple[dict, list[Change]]:
    changes, _, _ = workspace.read_commits(
        case["repo_dir"], "", case["base_sha"], case["head_sha"], remote=False
    )
    return case, changes


def _json(path: Path | None) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")) if path else None
    except (OSError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m fangergate.service.llm")
    parser.add_argument("command", choices=["dump", "validate", "run"])
    parser.add_argument("case", type=Path)
    parser.add_argument("answer", type=Path, nargs="?")
    parser.add_argument("--pass", dest="role", choices=PASSES, default="finder")
    parser.add_argument("--chunk", type=int, default=0)
    parser.add_argument("--case", dest="case_id", help="which case of the file")
    parser.add_argument("--force", action="store_true", help="run: ignore stored answers")
    parser.add_argument("--findings", type=Path, help="the finder's answer for this chunk")
    parser.add_argument("--refutations", type=Path, help="the refuter's answer for this chunk")
    args = parser.parse_args(argv)
    cases = read_cases(args.case)
    if args.case_id:
        cases = [c for c in cases if c.get("case") == args.case_id]
    if args.command == "run":
        print(json.dumps(run(cases, args.force), indent=1))
        return 0
    if len(cases) != 1:
        parser.error("choose one case with --case")
    case, changes = load(cases[0])
    description, commits = case["description"], case["commits"]
    lookup = engine.lookup_for(
        changes, description, commits,
        lambda path: workspace.read_file(case["repo_dir"], "", case["head_sha"], path),
    )  # fmt: skip

    found: list[schema.Finding] = []
    if args.role != "finder":
        found, errors = schema.check_findings(_json(args.findings), lookup)
        if errors or not found:
            parser.error(f"--findings needs a valid finder answer with findings: {errors}")
    ids = range(len(found))

    if args.command == "dump":
        context = build_context(
            case["repo_dir"], case["base_sha"], case["head_sha"], description, commits, ""
        )
        chunks = prompts.chunks(changes, context, description, commits)
        if not 0 <= args.chunk < len(chunks):
            parser.error(f"the case has {len(chunks)} chunks")
        chunk = chunks[args.chunk]
        user = chunk.data
        if args.role != "finder":
            refuted = None
            if args.role == "judge":
                refuted, errors = schema.check_verdicts(_json(args.refutations), "refuted", ids)
                if errors:
                    parser.error(f"--refutations: {errors}")
            user += "\n" + engine.candidates(found, lookup, refuted)
        tool = PASSES[args.role]["toolSpec"]
        sys.stdout.buffer.write(
            (
                f"# prompt {prompts.VERSION}, {args.role}, chunk {args.chunk + 1} of {len(chunks)}\n"
                f"# SYSTEM\n{prompts.system(args.role, chunk.languages)}\n"
                f"# USER\n{user}\n"
                f"# ANSWER: you have no tools; answer with only the JSON of {tool['name']}\n"
                f"{json.dumps(tool['inputSchema']['json'], indent=1)}\n"
            ).encode(errors="replace")
        )
        return 0

    if args.answer is None:
        parser.error("validate needs the answer file")
    if args.role == "finder":
        found, errors = schema.check_findings(_json(args.answer), lookup)
        output = {"errors": errors, "findings": [f.__dict__ for f in found]}
    else:
        verdicts, errors = schema.check_verdicts(_json(args.answer), _VERDICT[args.role], ids)
        output = {"errors": errors, "verdicts": verdicts}
        if args.role == "judge" and not errors:
            output["findings"] = [f.__dict__ for n, f in enumerate(found) if verdicts[n]]
    print(json.dumps(output, indent=1))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
