"""Publish a run as a commit status on the pull request head. Off by default."""

import json
import logging
import os
import urllib.request

from fangergate.domain.run import Run
from fangergate.service.github import parse_pr_url

_STATES = {"passed": "success", "failed": "failure", "error": "error"}


def publish_status(run: Run) -> None:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    enabled = os.environ.get("FANGERGATE_PUBLISH_STATUS", "").strip() == "1"
    # dedup_key marks webhook runs: manual ones are for testing only.
    if not (enabled and token and run.dedup_key and run.result):
        return
    owner, repo, _ = parse_pr_url(run.pr_url)
    body = {
        "state": _STATES[run.result],
        "context": "fangergate",
        "description": f"{run.result}: run {run.id}",
    }
    request = urllib.request.Request(
        f"https://api.github.com/repos/{owner}/{repo}/statuses/{run.head_sha}",
        data=json.dumps(body).encode(),
        headers={"Accept": "application/vnd.github+json", "User-Agent": "fangergate"},
    )
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        urllib.request.urlopen(request, timeout=30).close()
    except OSError as error:
        logging.getLogger(__name__).warning(
            "status of run %s not published: %s", run.id, type(error).__name__
        )
