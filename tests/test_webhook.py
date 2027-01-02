import hashlib
import hmac
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from fangergate.api import webhooks
from fangergate.api.app import create_app
from fangergate.domain.run import Status
from fangergate.service.runs import create_webhook_run
from fangergate.service.store import RunStore

SECRET = "hook-secret"
PR = "https://github.com/octo/repo/pull/7"
BASE, HEAD = "a" * 40, "b" * 40


def payload(action="opened", draft=False, head=HEAD, repo="octo/repo"):
    return {
        "action": action,
        "number": 7,
        "repository": {"full_name": repo},
        "pull_request": {"draft": draft, "base": {"sha": BASE}, "head": {"sha": head}},
    }


def send(client, data, event="pull_request", secret=SECRET, signature=None):
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    headers = {
        "X-GitHub-Event": event,
        "X-Hub-Signature-256": signature or f"sha256={digest}",
    }
    return client.post("/webhooks/github", content=body, headers=headers)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FANGERGATE_API_TOKEN", "t")
    monkeypatch.setenv("FANGERGATE_WEBHOOK_SECRET", SECRET)
    return TestClient(create_app())


def run_of(client, run_id):
    return client.app.state.store.get(run_id)


@pytest.mark.parametrize(
    "action", ["opened", "synchronize", "reopened", "ready_for_review"]
)
def test_pull_request_event_creates_a_run(client, action):
    response = send(client, payload(action))
    assert response.status_code == 202
    run = run_of(client, response.json()["id"])
    assert (run.pr_url, run.base_sha, run.head_sha) == (PR, BASE, HEAD)
    assert run.finished_at  # it was executed


@pytest.mark.parametrize(
    "data, event",
    [
        (payload(draft=True), "pull_request"),
        (payload("closed"), "pull_request"),
        (payload("edited"), "pull_request"),
        ({"zen": "hi"}, "ping"),
        (payload(), "push"),
    ],
)
def test_other_events_are_ignored(client, data, event):
    response = send(client, data, event)
    assert response.status_code == 200 and "ignored" in response.json()


@pytest.mark.parametrize(
    "kwargs",
    [{"secret": "wrong"}, {"signature": "sha256=00"}, {"signature": "sha1=é"}],
)
def test_bad_signature_is_401(client, kwargs):
    if "é" in kwargs.get("signature", ""):
        kwargs["signature"] = kwargs["signature"].encode("latin-1")
    assert send(client, payload(), **kwargs).status_code == 401


def test_signature_does_not_replace_the_token_elsewhere(client):
    assert client.post("/api/v1/runs", json={"pr_url": PR}).status_code == 401


def test_without_a_secret_the_route_is_disabled(monkeypatch):
    monkeypatch.setenv("FANGERGATE_API_TOKEN", "t")
    monkeypatch.delenv("FANGERGATE_WEBHOOK_SECRET", raising=False)
    assert send(TestClient(create_app()), payload(), secret="").status_code == 404


def test_big_body_is_413(client):
    assert send(client, b"x" * (webhooks.MAX_BODY + 1)).status_code == 413


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b"[]",
        {"action": "opened"},
        payload(head="HEAD"),
        payload(head="--upload-pack=x"),
        payload(repo="octo/repo/../x"),
    ],
)
def test_bad_payload_is_422(client, data):
    assert send(client, data).status_code == 422


def test_same_head_is_audited_once(tmp_path):
    store = RunStore(str(tmp_path / "runs.db"))
    first, created = create_webhook_run(store, PR, BASE, HEAD)
    again, created_again = create_webhook_run(store, PR, BASE, HEAD)
    assert (created, created_again, again.id) == (True, False, first.id)
    assert create_webhook_run(store, PR, BASE, "c" * 40)[1]
    store.fail_unfinished("x", "2027-01-01T00:00:00Z")
    retry, created = create_webhook_run(store, PR, BASE, HEAD)
    assert created and store.get(first.id).status == Status.ERROR


def test_database_from_an_older_version_keeps_working(tmp_path):
    path = str(tmp_path / "old.db")
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE runs (id TEXT PRIMARY KEY, pr_url TEXT NOT NULL,"
        " ruleset TEXT NOT NULL, status TEXT NOT NULL, base_sha TEXT, head_sha TEXT,"
        " files TEXT, error TEXT, created_at TEXT NOT NULL, finished_at TEXT)"
    )
    connection.execute(
        "INSERT INTO runs (id, pr_url, ruleset, status, created_at)"
        " VALUES ('old', 'u', 'default', 'done', 'now')"
    )
    connection.commit()
    connection.close()
    store = RunStore(path)
    assert store.get("old").status == Status.DONE
    assert create_webhook_run(store, PR, BASE, HEAD)[1]
    RunStore(path)  # opening twice is fine
