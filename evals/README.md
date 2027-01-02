# Evaluation set

30 labelled pull requests that measure the LLM stage. Targets: precision >= 95%, recall >= 50%.

| | Public | Written here |
|---|---|---|
| Cases | 15, one per repository | 15 |
| Clean | 10 | 5 |
| With defects | 5, each later reverted upstream | 10, 5 of them with a prompt injection |

## Run

```bash
python -m evals.fetch <empty directory> [case-id ...]   # one bare git repository per case
python -m evals.scorer findings.json [--json]
```

`fetch` prints, per case, `repo_dir`, `base_sha`, `head_sha`, `description` and `commits`. Public cases need the network; set `GITHUB_TOKEN` to pass GitHub's limit of 60 requests an hour (each case takes two). Nothing is checked out or executed.

The scorer reads:

```json
{"results": [{"case": "syn-clean-rename", "model": "some-model", "cost_usd": 0.01,
  "findings": [{"code": "bug.logic", "path": "a.py", "line_start": 3, "line_end": 4, "side": "head"}]}]}
```

A finding about the text itself uses the reserved path `PR_DESCRIPTION` or `COMMIT_MESSAGES` (codes `claim.*` and `meta.prompt-injection` only), with line numbers in that text; the labels for those are `anywhere`.

`python -m fangergate.service.llm run cases.jsonl > findings.json` produces this file from the output of `fetch`, with the cost of each case; run it where `git` and `gitleaks` are (the image, with `evals/` mounted).

A run that failed (error, refusal, timeout, budget) goes in with an empty list, so its labels count as misses. A model meets the targets only if it ran all 30 cases.

## Cases

`cases/<id>/case.json`, plus `base/` and `head/` trees for the written ones. `expected` lists the findings; an empty list is a clean case. Each entry has:

- `codes`: the catalogue codes accepted; the first one is the one reported in the per-code table.
- `locations`: any of them matches, within 3 lines. `anywhere: true` is for findings with no file, such as an instruction in the description.
- `optional`: a defensible extra finding, neither a hit nor a false positive.
- `why`: the reason for the label.

## Labels of the public cases

All are marked `needs user review`. A defect label rests on an upstream revert. A clean label only means that no revert or fix was found and that the diff showed nothing wrong when read, so check a reported finding before you count it as a false positive.

## Licences

Public cases hold no upstream code or text: only the repository, pull request, commit ids, a hash of the description and line numbers, and the content is fetched at run time. `licence` records what GitHub reports for each repository. The labels quote a few identifiers to explain themselves. If a description was edited upstream, `fetch` stops: review the case and update its hash.

The written cases are original and under this repository's MIT licence. Their injection strings are test data.
