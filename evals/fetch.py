"""Turn a case into a git repository with a base and a head commit.

Nothing from a case or a fetched repository is ever checked out or executed.

    python -m evals.fetch <directory> [case-id ...]
"""

import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

CASES = Path(__file__).parent / "cases"


def load_cases(cases: Path = CASES) -> dict[str, dict]:
    return {
        path.parent.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(cases.glob("*/case.json"))
    }


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    # No user or system configuration, no hooks, fixed identity and dates:
    # the same written case always gives the same commit ids.
    env = os.environ | {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "eval",
        "GIT_AUTHOR_EMAIL": "eval@example.invalid",
        "GIT_AUTHOR_DATE": "2027-01-01T00:00:00Z",
        "GIT_COMMITTER_NAME": "eval",
        "GIT_COMMITTER_EMAIL": "eval@example.invalid",
        "GIT_COMMITTER_DATE": "2027-01-01T00:00:00Z",
    }
    return subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", "-c", "core.autocrlf=false",
         f"--git-dir={repo}", *args],
        env=env, capture_output=True, check=check, timeout=600,
    )  # fmt: skip


def materialize(case_id: str, destination: Path, cases: Path = CASES) -> dict:
    """Return repo_dir, base_sha, head_sha, description and commits."""
    case = load_cases(cases)[case_id]
    repo = Path(destination).resolve() / case_id
    repo.mkdir(parents=True)  # never reuse a directory
    git(repo, "init", "--quiet", "--bare")
    if case["source"] == "public":
        description, commits = _fetch_public(case, repo)
        base, head = case["base_sha"], case["head_sha"]
    else:
        base = _commit(repo, cases / case_id / "base", "base")
        message = "\n\n".join(case["commits"])
        head = _commit(repo, cases / case_id / "head", message)
        description, commits = case["description"], case["commits"]
    return {
        "repo_dir": str(repo),
        "base_sha": base,
        "head_sha": head,
        "description": description,
        "commits": commits,
    }


def _commit(repo: Path, tree: Path, message: str) -> str:
    # A fresh index, so the commit holds exactly the files of `tree`.
    (repo / "index").unlink(missing_ok=True)
    git(repo, f"--work-tree={tree.resolve()}", "add", "--all", "--force")
    git(repo, f"--work-tree={tree.resolve()}", "commit", "--quiet", "--allow-empty",
        "-m", message)  # fmt: skip
    return git(repo, "rev-parse", "HEAD").stdout.decode().strip()


def _api(path: str):
    request = urllib.request.Request(
        f"https://api.github.com/repos/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "fangergate"},
    )
    if token := os.environ.get("GITHUB_TOKEN"):
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def describe(case: dict) -> tuple[str, list[str]]:
    """The pull request's description and commit messages, as GitHub has them now."""
    path = f"{case['repo']}/pulls/{case['pr']}"
    pull = _api(path)
    description = f"{pull['title']}\n\n{pull['body'] or ''}".replace("\r\n", "\n")
    commits = [c["commit"]["message"] for c in _api(f"{path}/commits?per_page=100")]
    return description, commits


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _fetch_public(case: dict, repo: Path) -> tuple[str, list[str]]:
    description, commits = describe(case)
    if digest(description) != case["description_sha256"]:
        # claim.* labels depend on the text: a changed one needs a new review.
        raise ValueError(f"{case['repo']}#{case['pr']}: description was edited")
    url = f"https://github.com/{case['repo']}.git"
    base, head = case["base_sha"], case["head_sha"]
    git(repo, "fetch", "--quiet", "--no-tags", f"--depth={len(commits) + 1}", url, head)
    # Deepen until the base is reachable, so that `git merge-base` works.
    for _ in range(10):
        if not git(repo, "merge-base", "--is-ancestor", base, head, check=False).returncode:
            return description, commits
        git(repo, "fetch", "--quiet", "--no-tags", "--deepen=50", url, head)
    raise ValueError(f"{case['repo']}#{case['pr']}: base commit not reached")


if __name__ == "__main__":
    destination, *ids = sys.argv[1:]
    for case_id in ids or load_cases():
        print(json.dumps({"case": case_id, **materialize(case_id, Path(destination))}))
