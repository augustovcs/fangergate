"""What FangerGate needs from GitHub."""

import json
import re
import urllib.error
import urllib.request


class RunError(Exception):
    """A failure whose message is safe to show in the run."""


_PR_URL = re.compile(
    r"https://github\.com/([A-Za-z0-9_-]+)/([A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)"
)


def parse_pr_url(url: str) -> tuple[str, str, int]:
    """Return (owner, repo, number), or raise ValueError."""
    match = _PR_URL.fullmatch(url)
    if not match or match[2] in (".", ".."):
        raise ValueError("expected https://github.com/<owner>/<repo>/pull/<number>")
    return match[1], match[2], int(match[3])


def fetch_pr_text(owner: str, repo: str, number: int, token: str) -> tuple[str, list[str]]:
    """Return (title and description, commit messages). Untrusted text."""
    pull = _get(f"repos/{owner}/{repo}/pulls/{number}", token)
    # shortcut: the first 100 commits only; paginate when claims in later ones matter.
    commits = _get(f"repos/{owner}/{repo}/pulls/{number}/commits?per_page=100", token)
    description = f"{pull.get('title') or ''}\n\n{pull.get('body') or ''}".strip()
    return description, [commit["commit"]["message"] for commit in commits]


def fetch_pr_commits(owner: str, repo: str, number: int, token: str) -> tuple[str, str]:
    """Return (base_sha, head_sha)."""
    pull = _get(f"repos/{owner}/{repo}/pulls/{number}", token)
    return pull["base"]["sha"], pull["head"]["sha"]


def _get(path: str, token: str):
    request = urllib.request.Request(
        f"https://api.github.com/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "fangergate"},
    )
    if token:
        # Unredirected: the token must not follow a redirect to another host.
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise RunError("pull request not found or no access") from error
        raise RunError(f"GitHub answered {error.code}") from error
    except urllib.error.URLError as error:
        raise RunError("could not reach GitHub") from error
