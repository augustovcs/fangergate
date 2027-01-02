import sqlite3
import subprocess
from dataclasses import replace

import pytest

from fangergate.checks import tests as tests_check
from fangergate.domain.rule import Change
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
    changes, _, paths = workspace.read_changes(url, 7, base, head, "")
    assert paths == {"keep", "new file", "renamed"}
    contents = {c.file.path: (c.base, c.head) for c in changes}
    assert contents["keep"] == (b"keep\n" * 20, b"changed\n")
    assert contents["drop"] == (b"drop\n" * 20, None)
    files = [c.file for c in changes]
    assert sorted(files, key=lambda f: f.path) == [
        ChangedFile("drop", "deleted"),
        ChangedFile("keep", "modified"),
        ChangedFile("new file", "added"),
        ChangedFile("renamed", "renamed", "old"),
    ]


def test_versions_from_earlier_commits_are_read(origin, tmp_path):
    url, base, _ = origin
    repo = tmp_path / "origin"
    git(repo, "switch", "-q", "feature")
    for content in ("temporary\n", "final\n"):
        (repo / "keep").write_text(content)
        git(repo, "commit", "-qam", content)
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/pull/7/head", head)
    _, history, _ = workspace.read_changes(url, 7, base, head, "")
    assert ("keep", b"temporary\n") in history
    assert ("keep", b"final\n") not in history


def test_removing_code_with_its_test_passes_and_unrelated_code_does_not(tmp_path):
    repo = tmp_path / "origin"
    (repo / "tests").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "uploadpack.allowFilter", "true")
    git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    (repo / "live.py").write_text("def total():\n    return 1\n")
    (repo / "dead.py").write_text("def old():\n    return 2\n")
    for name, symbol in (("live", "total"), ("dead", "old")):
        test = f"from {name} import {symbol}\n\ndef test_{name}():\n    assert {symbol}()\n"
        (repo / "tests" / f"test_{name}.py").write_text(test)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "start")
    base = git(repo, "rev-parse", "HEAD")

    def audit(*removed):
        git(repo, "switch", "-q", "--detach", base)
        git(repo, "rm", "-q", *removed)
        git(repo, "commit", "-qm", "remove")
        head = git(repo, "rev-parse", "HEAD")
        git(repo, "update-ref", "refs/pull/7/head", head)
        changes, _, paths = workspace.read_changes(repo.as_uri(), 7, base, head, "")
        return [v.file for v in tests_check.check(changes, paths)]

    assert audit("dead.py", "tests/test_dead.py") == []
    assert audit("dead.py", "tests/test_live.py") == ["tests/test_live.py"]


def finished_run(tmp_path):
    store = RunStore(str(tmp_path / "runs.db"))
    execute_run(store, create_run(store, PR, "default"))
    return store.get(store._execute("SELECT id FROM runs")[0]["id"])


def test_run_ends_done_with_the_files(monkeypatch, tmp_path):
    files = [ChangedFile("a", "added")]
    changes = [Change(files[0], head=b"x")]
    monkeypatch.setattr(github, "fetch_pr_commits", lambda *a: ("base", "head"))
    monkeypatch.setattr(workspace, "read_changes", lambda *a, **k: (changes, [], frozenset()))
    run = finished_run(tmp_path)
    assert (run.status, run.head_sha) == (Status.DONE, "head")
    assert [replace(f, id=None) for f in run.files] == files
    assert run.finished_at and run.error is None
    assert (run.result, run.violations) == ("passed", [])


def test_run_with_a_deleted_test_fails(monkeypatch, tmp_path):
    changes = [Change(ChangedFile("test_a.py", "deleted"), base=b"def test_a(): pass")]
    monkeypatch.setattr(github, "fetch_pr_commits", lambda *a: ("base", "head"))
    monkeypatch.setattr(workspace, "read_changes", lambda *a, **k: (changes, [], frozenset()))
    run = finished_run(tmp_path)
    assert (run.result, run.violations[0].rule_id) == ("failed", "tests.deleted")


def test_too_big_and_linked_files_are_not_read(origin, monkeypatch):
    url, base, head = origin
    monkeypatch.setattr(workspace, "MAX_BLOB", 10)
    changes, _, _ = workspace.read_changes(url, 7, base, head, "")
    assert any(c.unreadable for c in changes)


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
        workspace.read_changes((tmp_path / "no").as_uri(), 1, "a", "b", "s3cret")
    assert "s3cret" not in str(error.value)


def test_reading_does_not_wait_for_a_writer(tmp_path):
    store = RunStore(str(tmp_path / "runs.db"))
    run = create_run(store, PR, "default")
    writer = sqlite3.connect(tmp_path / "runs.db")
    writer.execute("BEGIN EXCLUSIVE")
    assert store.get(run.id) == run
    writer.close()


def test_restart_fails_unfinished_runs(tmp_path):
    store = RunStore(str(tmp_path / "runs.db"))
    run = create_run(store, PR, "default")
    store.fail_unfinished("interrupted by a restart", "2027-01-01T00:00:00Z")
    assert store.get(run.id).status == Status.ERROR
