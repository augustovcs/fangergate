<p align="center">
  <img src="docs/assets/cover.png" alt="FangerGate" width="100%">
</p>

<p align="center"><b>Quality management for agentic software workflows.</b></p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.13-3670A0?style=flat-square" alt="Python 3.13">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square" alt="FastAPI">
  <img src="https://img.shields.io/badge/Docker-one%20image-2496ED?style=flat-square" alt="Docker, one image">
  <img src="https://img.shields.io/badge/license-MIT-green?style=flat-square" alt="MIT license">
  <img src="https://img.shields.io/badge/status-in%20development-orange?style=flat-square" alt="In development">
</p>

Coding agents now write pull requests and review them too. FangerGate audits that work from the outside: it clones the pull request, runs the tests itself, checks your rules and sets a pass or fail status on the PR.

It is meant for teams, or single developers, who let agents open and review pull requests and need proof that the rules were followed.

> **Status:** in development. Pull requests get a verdict from the static rules of stage 1. The sections below also describe what is not built yet; the [roadmap](#roadmap) says which is which.

## Quick start

You need Docker.

```bash
git clone https://github.com/augustovcs/fangergate.git
cd fangergate
docker compose build
docker compose run --rm fangergate pytest
```

To start the API, copy `.env.example` to `.env`, set `FANGERGATE_API_TOKEN` to a long random value and run:

```bash
docker compose up
curl http://localhost:8000/health
```

## What it catches

### Weakened tests

**What happens.** The build turns green because a failing test was deleted, marked `skip`, or had its assert loosened. Coverage can stay the same.

**How FangerGate finds it.** It compares the tests before and after the change. Then it makes small deliberate errors in the code (mutation testing) and runs the suite again. If the tests still pass, they are not checking that line.

```diff
- assert total == 90
+ assert total > 0
```

### False claims

**What happens.** The agent writes "all tests pass" or "I added the migration", and it is not true.

**How FangerGate finds it.** It never takes the message as proof. It runs the tests, looks for the file in the diff, and marks every claim it cannot confirm.

### Broken architecture

**What happens.** A lower layer starts importing a higher one, often after the rule dropped out of the agent's context.

**How FangerGate finds it.** The rule lives in the ruleset, not in the agent's memory, and is checked on the code.

```python
# fangergate/domain/order.py
from fangergate.api import routes  # domain must not import api
```

### Security problems

**What happens.** A token is committed, or an insecure pattern slips in.

**How FangerGate finds it.** Secret scanning and static analysis on the change.

### Rubber-stamp review

**What happens.** The reviewing agent approves everything, and becomes more lenient over many hours of work.

**How FangerGate finds it.** It checks that a review happened before the merge, plants pull requests with known defects to see which ones get approved, and tracks approval rate and comment length over time.

### Lost context

**What happens.** The agent re-reads the same files in a loop, or forgets an instruction after its context is compacted.

**How FangerGate finds it.** The workflow sends events (step, tool, tokens), and FangerGate looks for the loop or the broken rule.

## Three stages of validation

1. **Without executing code** (rules on the text of the change). Built; see below.
2. **With code execution**: tests, mutants and a sandbox ([#10](https://github.com/augustovcs/fangergate/issues/10)). Not built.
3. **An LLM on top of the code**, through AWS Bedrock, for what rules cannot decide. Not built.

The verdict judges the pull request. FangerGate never changes its code.

### What stage 1 checks today

| Rule | Catches | Misses |
|---|---|---|
| `tests.deleted` | a Python test or a literal `parametrize` case that disappeared; a test renamed or moved with its body or name kept is not one, and neither is a test removed together with the code it used (see below) | a test command narrowed outside pytest's own settings (CI, Makefile, `PYTEST_ADDOPTS`) |
| `tests.skipped` | new `skip`, `skipif`, `xfail`, `pytestmark`, `pytest.skip()`, `__test__ = False`, `collect_ignore`, markers under another name, a changed condition around a skip, collection hooks, and pytest settings that collect less (`testpaths`, `python_files`, `norecursedirs`, `python_functions`, `python_classes`, deselecting `addopts`) | a new configuration file that shadows an unchanged one, markers and conditions built in unchanged files or computed at run time (an environment variable, for example) |
| `tests.assert-loosened` | an assert removed, or replaced by a weaker kind (`== 90` to `> 0`), or a wider tolerance (`approx`, `isclose`, `allclose`, `assertAlmostEqual`, `abs(x - y) < t`), or one that stops mattering: wrapped in a `try` or `suppress` that swallows it, after an early `return` or skip, or behind a new condition; helpers and fixtures under `tests/` count too | another expected value (`== 90` to `== 0`), a tolerance computed at run time or defined in another file, asserts in helpers defined outside `tests/` and the changed test files, a dropped call to a helper in an unchanged file, code that raises before the assert is reached |
| `architecture.forbidden-import` | a new Python import from a lower layer to a higher one, relative and `import_module("...")` included | indirect imports through a module outside the layers, names built at run time |
| `security.secret` | a secret gitleaks recognises, in the final files or in any commit of the pull request; `gitleaks:allow` and the repository's gitleaks files are ignored | secrets with no known pattern, inside archives or binaries, or only in a commit message or a merge commit later undone |
| `security.insecure-pattern` | new matches of the rules in `fangergate/checks/semgrep.yml` (Python, JavaScript, TypeScript): dynamic code, shells, unsafe loading, TLS off, weak hashes, hand-built SQL, unsafe HTML; `nosemgrep` and `.semgrepignore` are ignored | anything outside that short list, data flow across functions, aliased imports of some calls, YAML, Dockerfiles and other configuration |

A deleted test passes only when every piece of project code it used is shown to be gone in the same pull request: a deleted module, or a top-level function, class or constant that no longer exists in its module, and that did not move or get renamed with the same body. Everything doubtful still fails, among them: fixtures other than the built-in ones, helpers or globals of the test file, test classes with setup or data, imports of third-party packages or of `os`, `subprocess` and the like, removed methods of a class that remains, and packages outside the repository root or `src/`. A symbol renamed and edited at the same time counts as removed, and so does a constant renamed. Fewer `parametrize` cases are still reported.

Files in a language a rule does not understand (Go, Java, shell and others) are left out of that rule: they do not fail the pull request and nothing is reported about them, tests included. So a `pass` says nothing about that code. `security.secret` reads every file. The scanners run on copies of the changed files, offline.

The layer contracts live in `fangergate/checks/layers.toml`, by repository. Where there is none, the rule does not apply and the run lists it in `skipped_rules`.

The test rules read Python only. A file a rule does understand but cannot read or parse (over 5 MiB, submodule, symlink, syntax error) is `not_verifiable`.

### Gaps stage 1 leaves open

These are known and not covered. They are left for the LLM stage, which is not built.

- A changed expected value: `== 90` to `== 0` passes.
- Layer rules for other repositories: only FangerGate has a contract, and adding one means editing `layers.toml` and rebuilding the image.
- Indirect imports through a module outside the layers, and module names built at run time: both pass without a word.
- Insecure patterns outside the short list. YAML (CI workflows included), Dockerfiles and other configuration are not analysed at all.
- Secrets inside archives or binary files, and in commit messages.

A `pass` says nothing about any of these.

## How it works

<p align="center">
  <img src="docs/assets/how-it-works.png" alt="Pull request, evidence, checks and verdict, with the input and output of each step" width="100%">
</p>

Rules that tests and scanners cannot decide go to a **semantic check**. It approves only when it can point to the evidence in the code. When in doubt, it fails.

### The verdict

| Result | Meaning |
|---|---|
| `pass` | every rule in the ruleset was verified and met |
| `fail` | a rule was broken (`violated`) or could not be confirmed (`not_verifiable`) |
| `error` | FangerGate itself failed; there is no verdict and the merge stays blocked |

A rule that cannot be checked at all is refused when the ruleset loads.

Example of a report:

```json
{
  "verdict": "fail",
  "violations": [
    {
      "rule_id": "tests.assert-loosened",
      "file": "tests/test_order.py",
      "line": 14,
      "reason": "violated",
      "evidence": "assert total == 90 became assert total > 0"
    }
  ]
}
```

## Checks and tools

| Area | Checks | Python | TypeScript |
|---|---|---|---|
| Tests | run, deleted or skipped tests, mutants | pytest, mutmut | Vitest or Jest, Stryker |
| Architecture | forbidden imports between layers | import-linter | dependency-cruiser |
| Security | insecure patterns, secrets | Semgrep, gitleaks | Semgrep, gitleaks |
| Review and context | reviews, planted defects, workflow events | language independent | language independent |

This table is the target; [what stage 1 checks today](#what-stage-1-checks-today) is narrower. Python comes first and TypeScript second. .NET, Java, C++ and Rust are candidates for later, each as a new adapter.

## Automatic intake

Pull requests enter by themselves through `POST /webhooks/github`. Set `FANGERGATE_WEBHOOK_SECRET`; without it the route is disabled. The route does not use the bearer token: it checks the `X-Hub-Signature-256` signature of the body.

`pull_request` events `opened`, `synchronize`, `reopened` and `ready_for_review` create a run. Drafts and other events are ignored, a body over 1 MiB is refused, and the same repository, pull request and head commit is audited once (a run that ended in `error` may be retried).

The webhook is not registered on GitHub yet, and the service listens only on your machine. `POST /api/v1/runs` remains for manual testing.

With `FANGERGATE_PUBLISH_STATUS=1`, the verdict of a webhook run is published as a `fangergate` commit status on the head commit. It is off by default and has not been tried against GitHub.

## Web panel

Open http://localhost:8000 and log in with `FANGERGATE_API_TOKEN`. It lists the latest runs and shows each run's violations and changed files. **Re-run** starts a manual run of the same pull request at its current head; manual runs publish no commit status.

Outside Docker, build the script first with `tsc -p web`.

## Panel

`http://localhost:8000/` lists the runs. A run shows its verdict, violations, changed files and the ordered steps with their duration. Each changed file opens on its own page (`/<name>/<id>`) with the diff, each finding on its line, and for every rule what it examined in that file.

The clone is deleted after the run, so the diff is stored: changed lines with three lines around them, at most 2000 rows per file, 500 characters per line and 2 million characters per run; the page says when something was cut. Lines holding a secret that gitleaks recognises are replaced before they are stored. **A secret it does not recognise is stored with the code**, in the SQLite volume, behind the token. Runs made before this view have no file pages.

## API

| Route | Purpose |
|---|---|
| `POST /webhooks/github` | GitHub `pull_request` events, signed |
| `GET /api/v1/runs` | latest 100 runs |
| `POST /api/v1/runs` | manual testing: `{"pr_url": "...", "ruleset": "..."}` |
| `GET /api/v1/runs/{id}` | status, verdict and cost |
| `GET /api/v1/runs/{id}/violations` | rule, file, line, reason and evidence |
| `GET /api/v1/files/{id}` | diff, findings and rule trace of one changed file |
| `POST /api/v1/runs/{id}/events` | events from the agent workflow |
| `GET /api/v1/rules` | loaded rules |
| `GET`, `PUT /api/v1/repos/{owner}/{repo}/notes` | your notes about a repository for the review: `{"notes": "..."}`, 4000 characters at most |

The `/api/v1` routes use a bearer token, and the service listens only on your machine.

## Architecture

One Docker image, one process, SQLite for storage.

```text
fangergate/
  api/       HTTP interface
  service/   audit runs and their orchestration
  checks/    verification rules
  domain/    core types, free of frameworks
```

A layer imports only the layers below it, and a test enforces that.

## Roadmap

- [x] Docker image, compose and repository setup
- [x] FastAPI skeleton: health, auth, error format
- [x] Runs and pull request cloning
- [x] Automatic intake through a GitHub webhook
- [x] Stage 1: verdict and weakened-test rules for Python
- [x] Stage 1: forbidden imports between layers
- [x] Stage 1: committed secrets (gitleaks)
- [x] Stage 1: insecure patterns (Semgrep)
- [ ] Stage 2: run the tests and mutants in a sandbox
- [ ] Trap pull requests and scorecard
- [ ] Stage 3: semantic check with AWS Bedrock, reviewer drift, context audit
- [x] [Labelled evaluation set](evals/README.md) and scorer
- [ ] Evaluation of the semantic check on that set
- [ ] Prompt injection tests
- [ ] Claim extraction from the PR description
- [ ] Reviewer agent benchmark
- [ ] MCP server and rule search
- [ ] TypeScript adapter

## Safety and limits

**Only audit repositories you trust.** To check whether tests pass, FangerGate has to run them, and that means running code written by someone else. A malicious test could try to read your tokens or files.

The plan is to run those tests as a separate user with no access to tokens or to FangerGate's data ([#10](https://github.com/augustovcs/fangergate/issues/10)). That is not built yet, and even then a single container is not a full sandbox.

A `pass` means the written rules were met. It does not prove the code is correct.

## License

MIT.

Cover art: *The Tree Man*, Hieronymus Bosch, [Cleveland Museum of Art](https://clevelandart.org/art/2025.139), CC0.
