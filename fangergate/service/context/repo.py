"""Reads from the bare clone. Nothing is checked out or executed."""

import os

from fangergate.service import workspace
from fangergate.service.github import RunError


def token() -> str:
    return os.environ.get("GITHUB_TOKEN", "").strip()


def git(repo_dir: str, *args: str, stdin: bytes | None = None) -> str:
    return workspace._git(repo_dir, token(), *args, stdin=stdin).decode(errors="replace")


def _config(repo_dir: str, key: str) -> str:
    try:
        return git(repo_dir, "config", "--get", key).strip()
    except RunError:  # git exits 1 for a key that is not set
        return ""


def origin(repo_dir: str) -> str:
    return _config(repo_dir, "remote.origin.url")


def tree(repo_dir: str, sha: str) -> dict[str, str]:
    """Object id of every regular file: symlinks and submodules are left out."""
    entries = {}
    for entry in git(repo_dir, "ls-tree", "-r", "-z", sha).split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            mode, _, oid = meta.split(" ")
            if mode.startswith("100"):
                entries[path] = oid
    return entries


def read(repo_dir: str, oids: list[str]) -> dict[str, bytes | None]:
    """Content by object id, None when too large; one fetch for a blobless clone."""
    oids = sorted(set(oids))
    if not oids:
        return {}
    wanted = "\n".join(oids).encode() + b"\n"
    if _config(repo_dir, "remote.origin.promisor") == "true":
        # One request for all of them instead of one lazy fetch per blob.
        git(
            repo_dir, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "--quiet",
            "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
            "--filter=blob:none", "--stdin", "origin", stdin=wanted,
        )  # fmt: skip
    output = workspace._git(repo_dir, token(), "cat-file", "--batch", stdin=wanted)
    blobs, position = {}, 0
    for oid in oids:
        end = output.index(b"\n", position)
        size = int(output[position:end].split()[2])
        content = output[end + 1 : end + 1 + size]
        blobs[oid] = content if size <= workspace.MAX_BLOB else None
        position = end + size + 2
    return blobs
