import pytest
from fastapi.testclient import TestClient

from fangergate.api.app import create_app

PR = "https://github.com/octo/repo/pull/7"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FANGERGATE_API_TOKEN", "t")
    return TestClient(create_app(), headers={"Authorization": "Bearer t"})


def test_created_run_can_be_read_back(client):
    created = client.post("/api/v1/runs", json={"pr_url": PR})
    assert created.status_code == 202
    run = client.get(f"/api/v1/runs/{created.json()['id']}").json()
    assert (run["pr_url"], run["ruleset"], run["verdict"]) == (PR, "default", "error")
    assert run["created_at"].endswith("Z")


@pytest.mark.parametrize(
    "body",
    [
        {"pr_url": "http://github.com/octo/repo/pull/7"},
        {"pr_url": "https://github.com.evil.com/octo/repo/pull/7"},
        {"pr_url": "https://user:pw@github.com/octo/repo/pull/7"},
        {"pr_url": "https://github.com/octo/../pull/7"},
        {"pr_url": "https://github.com/octo/repo/pull/0"},
        {"pr_url": PR + "/files"},
        {"pr_url": PR + "\n"},
        {"pr_url": PR, "ruleset": "other"},
        {},
    ],
)
def test_bad_request_is_422(client, body):
    assert client.post("/api/v1/runs", json=body).status_code == 422


def test_violations_of_a_run(client):
    run_id = client.post("/api/v1/runs", json={"pr_url": PR}).json()["id"]
    body = client.get(f"/api/v1/runs/{run_id}/violations").json()
    assert body == {"verdict": "error", "violations": []}
    assert client.get("/api/v1/runs/nope/violations").status_code == 404


def test_rules_of_the_default_ruleset(client):
    body = client.get("/api/v1/rules").json()
    assert body["ruleset"] == "default"
    assert "tests.assert-loosened" in [rule["id"] for rule in body["rules"]]


def test_unknown_run_is_404(client):
    assert client.get("/api/v1/runs/nope").status_code == 404


def test_runs_need_a_token(client):
    response = client.post("/api/v1/runs", json={"pr_url": PR}, headers={"Authorization": ""})
    assert response.status_code == 401


def test_runs_are_listed_newest_first(client):
    assert client.get("/api/v1/runs").json() == {"runs": []}
    first, second = (
        client.post("/api/v1/runs", json={"pr_url": PR}).json()["id"] for _ in range(2)
    )
    runs = client.get("/api/v1/runs").json()["runs"]
    assert [run["id"] for run in runs] == [second, first]
    assert set(runs[0]) == {"id", "pr_url", "status", "verdict", "created_at"}
    unauthorized = client.get("/api/v1/runs", headers={"Authorization": ""})
    assert unauthorized.status_code == 401
