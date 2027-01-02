"""A throwaway clone of the audited repository."""

import base64
import os
import subprocess
import tempfile
from collections.abc import Callable

from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile
from fangergate.service.github import RunError

_CHANGES = {"A": "added", "D": "deleted", "R": "renamed"}
MAX_FILES = 2000
MAX_BLOB = 5 * 1024 * 1024


def _git(directory: str, token: str, *args: str, stdin: bytes | None = None) -> bytes:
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
            input=stdin,
            capture_output=True,
            check=True,
            timeout=120,
        ).stdout
    except subprocess.TimeoutExpired as error:
        raise RunError("git took too long") from error
    except subprocess.CalledProcessError as error:
        raise RunError("could not read the pull request with git") from error


def read_changes(
    url: str,
    number: int,
    base_sha: str,
    head_sha: str,
    token: str,
    fetched: Callable[[], None] = lambda: None,
    *,
    directory: str | None = None,
) -> tuple[list[Change], list[tuple[str, bytes | None]], frozenset[str]]:
    """Return the changed files, every version its commits added and the head tree.

    The clone is made in `directory` to be read again; without one it is thrown away.
    """
    if directory is None:
        with tempfile.TemporaryDirectory() as temporary:
            return read_changes(
                url, number, base_sha, head_sha, token, fetched, directory=temporary
            )
    # Bare and blobless: no file of the pull request is written out to run.
    _git(directory, token, "init", "--quiet", "--bare")
    _git(directory, token, "remote", "add", "origin", url)
    _git(
        directory, token, "fetch", "--quiet", "--no-tags",
        "--no-recurse-submodules", "--filter=blob:none",
        "origin", base_sha, head_sha, f"refs/pull/{number}/head",
    )  # fmt: skip
    fetched()
    return read_commits(directory, token, base_sha, head_sha)


def read_commits(
    directory: str, token: str, base_sha: str, head_sha: str, remote: bool = True
) -> tuple[list[Change], list[tuple[str, bytes | None]], frozenset[str]]:
    """What read_changes returns, from a repository that already has both commits.

    `remote` is false when there is no origin to fetch the file contents from.
    """
    # What the pull request changed is measured from where it branched.
    start = _git(directory, token, "merge-base", base_sha, head_sha).decode()
    raw = _git(
        directory, token, "diff", "--raw", "-z", "-M", "--no-abbrev",
        start.strip(), head_sha,
    )  # fmt: skip
    entries = parse_raw(raw.decode(errors="replace"))
    if len(entries) > MAX_FILES:
        raise RunError(f"pull request changes more than {MAX_FILES} files")
    tree = _git(directory, token, "ls-tree", "-r", "-z", "--name-only", head_sha)
    paths = frozenset(tree.decode(errors="replace").split("\0")) - {""}
    log = _git(
        directory, token, "log", "--no-merges", "--no-renames", "--raw", "-z",
        "--no-abbrev", "--format=", f"{base_sha}..{head_sha}",
    )  # fmt: skip
    added = {
        (file.path, oid)
        for file, _, (mode, oid) in parse_raw(log.decode(errors="replace"))
        if _is_file(mode)
    }
    if len(added) > MAX_FILES:
        raise RunError(f"pull request commits more than {MAX_FILES} file versions")
    wanted = {oid for _, *sides in entries for mode, oid in sides if _is_file(mode)}
    # The final versions are already among the changes.
    added = {(path, oid) for path, oid in added if oid not in wanted}
    blobs = _read_blobs(
        directory, token, sorted(wanted | {oid for _, oid in added}), remote
    )
    changes = [_change(file, old, new, blobs) for file, old, new in entries]
    return changes, [(path, blobs[oid]) for path, oid in sorted(added)], paths


def parse_raw(output: str) -> list[tuple[ChangedFile, tuple, tuple]]:
    """Parse `git diff --raw -z`: (file, (old mode, oid), (new mode, oid))."""
    parts = iter(output.split("\0"))
    entries = []
    for meta in parts:
        meta = meta.lstrip("\n")
        if not meta:
            continue
        old_mode, new_mode, old_oid, new_oid, status = meta[1:].split(" ")
        change = _CHANGES.get(status[0], "modified")
        path = next(parts)
        file = (
            ChangedFile(next(parts), change, path)
            if status[0] == "R"
            else ChangedFile(path, change)
        )
        entries.append((file, (old_mode, old_oid), (new_mode, new_oid)))
    return entries


def _is_file(mode: str) -> bool:
    return mode.startswith("100")


def _read_blobs(
    directory: str, token: str, oids: list[str], remote: bool = True
) -> dict[str, bytes | None]:
    """Content by object id; None for the ones over MAX_BLOB."""
    if not oids:
        return {}
    wanted = "\n".join(oids).encode() + b"\n"
    if remote:
        # One request for all of them instead of one lazy fetch per blob.
        _git(
            directory, token, "-c", "fetch.negotiationAlgorithm=noop", "fetch",
            "--quiet", "--no-tags", "--no-write-fetch-head",
            "--no-recurse-submodules", "--filter=blob:none", "--stdin", "origin",
            stdin=wanted,
        )  # fmt: skip
    sizes = _git(directory, token, "cat-file", "--batch-check", stdin=wanted)
    blobs: dict[str, bytes | None] = {}
    small = []
    for line in sizes.decode().splitlines():
        oid, _, size = line.split(" ")
        if int(size) > MAX_BLOB:
            blobs[oid] = None
        else:
            small.append(oid)
    if small:
        asked = "\n".join(small).encode() + b"\n"
        output = _git(directory, token, "cat-file", "--batch", stdin=asked)
        position = 0
        for oid in small:
            end = output.index(b"\n", position)
            size = int(output[position:end].split()[2])
            blobs[oid] = output[end + 1 : end + 1 + size]
            position = end + size + 2
    return blobs


def _change(file: ChangedFile, old: tuple, new: tuple, blobs: dict) -> Change:
    contents, unreadable = [], ""
    for mode, oid in (old, new):
        content = None
        if _is_file(mode):
            content = blobs[oid]
            if content is None:
                unreadable = f"file larger than {MAX_BLOB // 1024 // 1024} MiB"
        elif mode == "160000":
            unreadable = "submodule content is not read"
        elif mode == "120000":
            unreadable = "symbolic link"
        contents.append(content)
    return Change(file, *contents, unreadable)


def read_file(directory: str, token: str, sha: str, path: str) -> bytes | None:
    """The content of a path in a commit of the clone; None when it cannot be read."""
    if "\0" in path or "\n" in path:
        return None
    try:
        size = _git(directory, token, "cat-file", "-s", f"{sha}:{path}")
        if int(size) > MAX_BLOB:
            return None
        return _git(directory, token, "cat-file", "blob", f"{sha}:{path}")
    except RunError:
        return None
