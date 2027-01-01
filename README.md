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

FangerGate audits pull requests written and reviewed by coding agents. It gathers its own evidence and sets a pass or fail status on the PR.

> **Status:** in development. The container builds and runs its tests; no audit feature works yet. The sections below describe the design.

## Quick start

You need Docker.

```bash
git clone https://github.com/augustovcs/fangergate.git
cd fangergate
docker compose build
docker compose run --rm fangergate pytest
```

## Why it exists

### 1. "I ran the tests"

An agent reports that the suite passed, and it never ran. FangerGate runs the tests itself. The agent's message is a claim to check.

### 2. The tests got weaker

The build is green because a test was deleted, a `skip` appeared or an assert was loosened. FangerGate compares the tests before and after, then mutates the code to see whether anything still notices.

### 3. The review is a rubber stamp

The reviewing agent approves everything, and gets more lenient as the hours go by. FangerGate plants pull requests with known defects and tracks what the reviewer lets through.

### 4. The rule was forgotten

An architecture rule vanishes from the agent's context after compaction, and the next change breaks it. FangerGate checks the rule on the diff, whatever the agent remembers.

## How it works

<p align="center">
  <img src="docs/assets/how-it-works.png" alt="Pull request, evidence, checks, verdict" width="100%">
</p>

- **`pass`** means every rule in the ruleset was verified and met.
- **`fail`** covers everything else, with a reason: `violated` or `not_verifiable`.
- If FangerGate itself breaks, the run ends in `error` with no verdict, and the merge stays blocked.
- A rule that cannot be checked is refused when the ruleset loads.

## Checks

| Failure | What is checked | How |
|---|---|---|
| **Tests** | deleted or skipped tests, loosened asserts, surviving mutants | pytest, mutmut |
| **Claims** | files and packages that do not exist, test runs that never happened | diff, fresh run |
| **Architecture** | forbidden imports between layers | import-linter |
| **Security** | insecure patterns, committed secrets | Semgrep, gitleaks |
| **Review** | merge without review, planted defects approved, drift over time | GitHub data, trap PRs |
| **Context** | repeated re-reading, rules dropped after compaction | workflow events |

Rules that tests and scanners cannot decide go to a **semantic check**. It approves only when it can point to the evidence in the code. When in doubt, it fails.

## Roadmap

- [x] Docker image, compose and repository setup
- [ ] FastAPI skeleton: health, auth, error format
- [ ] Runs and pull request cloning
- [ ] Deterministic checks
- [ ] Trap pull requests and scorecard
- [ ] Semantic check, reviewer drift, context audit
- [ ] MCP server and rule search

## Limits

- A pass covers the written rules. It does not prove the code is correct.
- Running an audited repository's tests means running someone else's code. That process gets no tokens or API keys, but a single container does not isolate the filesystem. Audit only repositories you trust.

## License

MIT.

Cover art: *The Tree Man*, Hieronymus Bosch, [Cleveland Museum of Art](https://clevelandart.org/art/2025.139), CC0.
