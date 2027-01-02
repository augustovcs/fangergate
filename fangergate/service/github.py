"""What FangerGate needs from GitHub."""

import re

_PR_URL = re.compile(
    r"https://github\.com/([A-Za-z0-9_-]+)/([A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)"
)


def parse_pr_url(url: str) -> tuple[str, str, int]:
    """Return (owner, repo, number), or raise ValueError."""
    match = _PR_URL.fullmatch(url)
    if not match or match[2] in (".", ".."):
        raise ValueError("expected https://github.com/<owner>/<repo>/pull/<number>")
    return match[1], match[2], int(match[3])
