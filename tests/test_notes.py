from fastapi.testclient import TestClient

from fangergate.api.app import create_app


def test_notes_are_kept_by_repository_behind_the_token(monkeypatch):
    monkeypatch.setenv("FANGERGATE_API_TOKEN", "t0ken")
    client = TestClient(create_app())
    url = "/api/v1/repos/Octo/Repo/notes"
    assert client.get(url).status_code == 401
    client.headers["Authorization"] = "Bearer t0ken"
    assert client.get(url).json() == {"notes": ""}
    client.put(url, json={"notes": "first"})
    assert client.put(url, json={"notes": "money is in cents"}).status_code == 200
    assert client.get(url.lower()).json() == {"notes": "money is in cents"}
    assert client.put(url, json={"notes": "x" * 4001}).status_code == 422
