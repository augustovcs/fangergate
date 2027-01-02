import subprocess

import pytest

from fangergate.domain.run import ChangedFile, Status
from fangergate.service import github, workspace
from fangergate.service.runs import create_run, execute_run
from fangergate.service.store import RunStore

PR = "https://github.com/octo/repo/pull/7"


def git(directory, *args):
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(
        command, cwd=directory, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def origin(tmp_path):
    """A repository whose base moved on after the pull request branched."""
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "uploadpack.allowFilter", "true")
    git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    for name in ("keep", "drop", "old"):
        (repo / name).write_text(f"{name}\n" * 20)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "start")

    git(repo, "switch", "-qc", "feature")
    (repo / "keep").write_text("changed\n")
    (repo / "new file").write_text("new\n")
    (repo / "old").rename(repo / "renamed")
    (repo / "drop").unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "change")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/pull/7/head", head)

    git(repo, "switch", "-q", "main")
    (repo / "unrelated").write_text("later\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "later")
    return repo.as_uri(), git(repo, "rev-parse", "HEAD"), head


def test_lists_only_what_the_pull_request_changed(origin):
    url, base, head = origin
    files = workspace.changed_files(url, 7, base, head, "")
    assert sorted(files, key=lambda f: f.path) == [
        ChangedFile("drop", "deleted"),
        ChangedFile("keep", "modified"),
        ChangedFile("new file", "added"),
        ChangedFile("renamed", "renamed", "old"),
    ]


def finished_run(tmp_path):
    store = RunStore(str(tmp_path / "runs.db"))
    execute_run(store, create_run(store, PR, "default"))
    return store.get(store._execute("SELECT id FROM runs")[0]["id"])


def test_run_ends_done_with_the_files(monkeypatch, tmp_path):
    files = [ChangedFile("a", "added")]
    monkeypatch.setattr(github, "fetch_pr_commits", lambda *a: ("base", "head"))
    monkeypatch.setattr(workspace, "changed_files", lambda *a: files)
    run = finished_run(tmp_path)
    assert (run.status, run.files, run.head_sha) == (Status.DONE, files, "head")
    assert run.finished_at and run.error is None


def test_known_failure_is_shown(tmp_path):
    run = finished_run(tmp_path)
    assert (run.status, run.error) == (Status.ERROR, "could not reach GitHub")


def test_unknown_failure_hides_the_detail(monkeypatch, tmp_path):
    def boom(*args):
        raise ValueError("secret detail")

    monkeypatch.setattr(github, "fetch_pr_commits", boom)
    assert finished_run(tmp_path).error == "internal error"


def test_git_failure_does_not_leak_the_token(tmp_path):
    with pytest.raises(github.RunError) as error:
        workspace.changed_files((tmp_path / "no").as_uri(), 1, "a", "b", "s3cret")
    assert "s3cret" not in str(error.value)


def test_restart_fails_unfinished_runs(tmp_path):
    store = RunStore(str(tmp_path / "runs.db"))
    run = create_run(store, PR, "default")
    store.fail_unfinished("interrupted by a restart", "2027-01-01T00:00:00Z")
    assert store.get(run.id).status == Status.ERROR
