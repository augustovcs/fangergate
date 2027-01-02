"""A throwaway clone of the audited repository."""

import base64
import os
import subprocess
import tempfile

from fangergate.domain.run import ChangedFile
from fangergate.service.github import RunError

_CHANGES = {"A": "added", "D": "deleted", "R": "renamed"}


def _git(directory: str, token: str, *args: str) -> bytes:
    env = os.environ | {"GIT_TERMINAL_PROMPT": "0"}
    if token:
        # Through the environment: never in the argv, the URL or .git/config.
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env |= {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        }
    try:
        return subprocess.run(
            ["git", *args],
            cwd=directory,
            env=env,
            capture_output=True,
            check=True,
            timeout=120,
        ).stdout
    except subprocess.TimeoutExpired as error:
        raise RunError("git took too long") from error
    except subprocess.CalledProcessError as error:
        raise RunError("could not read the pull request with git") from error


def changed_files(
    url: str, number: int, base_sha: str, head_sha: str, token: str
) -> list[ChangedFile]:
    # Bare and blobless: no file of the pull request is written out to run.
    with tempfile.TemporaryDirectory() as directory:
        _git(directory, token, "init", "--quiet", "--bare")
        _git(directory, token, "remote", "add", "origin", url)
        _git(
            directory, token, "fetch", "--quiet", "--no-tags",
            "--no-recurse-submodules", "--filter=blob:none",
            "origin", base_sha, head_sha, f"refs/pull/{number}/head",
        )
        output = _git(
            directory, token, "diff", "--name-status", "-z", "-M",
            f"{base_sha}...{head_sha}",
        )
    return parse_name_status(output.decode(errors="replace"))


def parse_name_status(output: str) -> list[ChangedFile]:
    """Parse `git diff --name-status -z`: status, path, and a second path on renames."""
    parts = iter(output.split("\0"))
    files = []
    for status in parts:
        if not status:
            continue
        change = _CHANGES.get(status[0], "modified")
        path = next(parts)
        if status[0] == "R":
            files.append(ChangedFile(next(parts), change, path))
        else:
            files.append(ChangedFile(path, change))
    return files
