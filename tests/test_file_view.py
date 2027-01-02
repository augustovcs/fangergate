import os
import string
import uuid

import pytest
from fastapi.testclient import TestClient

from fangergate.api.app import create_app
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile, Run, Status, Violation
from fangergate.service import github, views, workspace
from fangergate.service.runs import create_run, execute_run

PR = "https://github.com/octo/repo/pull/7"
# Built here so that no scanner takes this file for a leak.
TOKEN = "ghp_" + (string.ascii_letters + string.digits)[5:41]
OLD_TOKEN = "ghp_" + (string.digits + string.ascii_letters)[3:39][::-1]
DEAD_TOKEN = "ghp_" + "".join((string.ascii_letters + string.digits)[i * 7 % 62] for i in range(36))
LINE = f'token = "{TOKEN}"\n'


def change(path, base, head, kind="modified"):
    return Change(
        ChangedFile(path, kind),
        None if base is None else base.encode(),
        None if head is None else head.encode(),
    )


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FANGERGATE_API_TOKEN", "t")
    return TestClient(create_app(), headers={"Authorization": "Bearer t"})


def audit(client, monkeypatch, changes, history=()):
    monkeypatch.setattr(github, "fetch_pr_commits", lambda *a: ("base", "head"))
    def read(*args, **kwargs):
        args[-1]()  # the fetch is over
        return changes, list(history), frozenset()

    monkeypatch.setattr(workspace, "read_changes", read)
    store = client.app.state.store
    run = create_run(store, PR, "default")
    execute_run(store, run)
    body = client.get(f"/api/v1/runs/{run.id}").json()
    assert body["status"] == "done", body
    files = {f["path"]: client.get(f"/api/v1/files/{f['id']}").json() for f in body["files"]}
    return body, files


def stored(client):
    path = client.app.state.store.path
    return b"".join(
        open(path + end, "rb").read() for end in ("", "-wal") if os.path.exists(path + end)
    )


def test_no_secret_reaches_the_database_or_the_api(client, monkeypatch):
    old = f'key = "{OLD_TOKEN}"\n'
    changes = [
        change("config.py", old + "x = 1\n", old + "x = 2\n" + LINE),
        change("removed.py", f't = "{DEAD_TOKEN}"\ny = 1\n', None, "deleted"),
    ]
    history = [("gone.py", LINE.encode())]
    run, files = audit(client, monkeypatch, changes, history)
    everything = stored(client) + str((run, files)).encode()
    everything += client.get(f"/api/v1/runs/{run['id']}/violations").content
    assert TOKEN.encode() not in everything
    assert OLD_TOKEN.encode() not in everything
    assert DEAD_TOKEN.encode() not in everything
    assert run["result"] == "failed"
    assert views.HIDDEN in [row[3] for row in files["config.py"]["diff"]["rows"]]
    assert views.HIDDEN in [row[3] for row in files["removed.py"]["diff"]["rows"]]


def test_every_line_of_a_private_key_is_hidden():
    key = "-----BEGIN PRIVATE KEY-----\nAAAABBBBCCCC\nDDDDEEEEFFFF\n-----END PRIVATE KEY-----"
    shown = views.diff(change("k.pem", None, key + "\n", "added"), [], {key})
    assert {row[3] for row in shown["rows"]} == {views.HIDDEN}


def test_file_page_says_what_each_rule_did(client, monkeypatch):
    test = "def test_a():\n    assert f() == 1\n"
    changes = [
        change("tests/test_a.py", test, "def test_a():\n    assert f()\n"),
        change("README.md", "a\n", "b\n"),
    ]
    run, files = audit(client, monkeypatch, changes)
    rules = {r["id"]: r for r in files["tests/test_a.py"]["rules"]}
    assert rules["tests.assert-loosened"]["outcome"] == "violated"
    assert any("1 asserts before, 1 after" in t for t in rules["tests.assert-loosened"]["examined"])
    assert rules["tests.deleted"]["outcome"] == "passed"
    assert rules["security.insecure-pattern"]["outcome"] == "passed"
    assert rules["architecture.forbidden-import"]["outcome"] == "not_applicable"
    assert files["tests/test_a.py"]["findings"][0]["line"] == 2
    assert "read the syntax tree of both versions" in rules["tests.skipped"]["examined"]
    readme = {r["id"]: r["outcome"] for r in files["README.md"]["rules"]}
    assert readme["security.secret"] == "passed"
    assert readme["tests.deleted"] == readme["security.insecure-pattern"] == "not_applicable"

    names = [step["name"] for step in run["steps"]]
    assert names == [
        "Fetch the pull request", "Read the changed files", "Test rules",
        "Secret scan", "Insecure patterns", "Layer imports", "Semantic check",
        "Result",
    ]  # fmt: skip
    assert run["steps"][-1]["outcome"] == "failed"
    assert run["steps"][2]["rules"]["tests.assert-loosened"] == "violated"
    assert all(step["ms"] >= 0 for step in run["steps"])


def test_an_added_file_is_not_said_to_have_two_versions(client, monkeypatch):
    changes = [change("tests/test_a.py", None, "def test_a():\n    assert 1\n", "added")]
    _, files = audit(client, monkeypatch, changes)
    examined = files["tests/test_a.py"]["rules"][0]["examined"]
    assert examined == ["read the syntax tree of the new version"]


def test_a_failed_run_shows_where_it_stopped(client):
    store = client.app.state.store
    run = create_run(store, PR, "default")
    execute_run(store, run)
    steps = client.get(f"/api/v1/runs/{run.id}").json()["steps"]
    assert [(s["name"], s["outcome"]) for s in steps] == [("Fetch the pull request", "failed")]


def test_rows_are_capped_and_findings_stay(monkeypatch):
    monkeypatch.setattr(views, "MAX_ROWS", 10)
    head = "".join(f"v{i} = {'x' * 600}\n" for i in range(100))
    finding = Violation("r", "a.py", 90, "violated", "e")
    shown = views.diff(change("a.py", None, head, "added"), [finding], set())
    assert shown["truncated"] and len(shown["rows"]) <= 12
    assert 90 in [row[2] for row in shown["rows"]]
    assert all(len(row[3]) <= views.MAX_LINE + 6 for row in shown["rows"])


def test_deleted_test_is_marked_on_the_old_side(client, monkeypatch):
    changes = [change("test_a.py", "def test_a():\n    assert 1\n", "x = 1\n")]
    _, files = audit(client, monkeypatch, changes)
    [finding] = files["test_a.py"]["findings"]
    assert (finding["side"], finding["line"]) == ("old", 1)


def test_file_page_has_its_own_url_and_the_same_policy(client):
    page = client.get(f"/src~app.py/{uuid.uuid4()}", headers={"Authorization": ""})
    assert page.status_code == 200
    assert page.headers["Content-Security-Policy"] == client.get("/").headers["Content-Security-Policy"]
    assert client.get(f"/api/v1/files/{uuid.uuid4()}", headers={"Authorization": ""}).status_code == 401
    assert client.get(f"/api/v1/files/{uuid.uuid4()}").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        f"/api/{uuid.uuid4()}",
        f"/health/{uuid.uuid4()}",
        f"/webhooks/{uuid.uuid4()}",
        f"/panel/{uuid.uuid4()}",
        "/a.py/not-an-id",
        f"/a/b.py/{uuid.uuid4()}",
    ],
)
def test_file_page_takes_no_other_route(client, path):
    assert client.get(path).status_code == 404


def test_run_from_before_the_view_still_opens(client):
    store = client.app.state.store
    store.save(Run("old", PR, "default", Status.DONE, "now", files=[ChangedFile("a", "added")]))
    store._execute("UPDATE runs SET steps = NULL WHERE id = 'old'")
    body = client.get("/api/v1/runs/old").json()
    assert (body["files"][0]["id"], body["steps"]) == (None, [])
