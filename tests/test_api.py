import pytest
from fastapi.testclient import TestClient

from fangergate.api.app import api_router, create_app

TOKEN = "test-token"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FANGERGATE_API_TOKEN", TOKEN)
    app = create_app()
    router = api_router()

    @router.get("/probe/{number}")
    def probe(number: int):
        return {"number": number}

    @router.get("/boom")
    def boom():
        raise ValueError("secret detail")

    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def test_health_needs_no_token(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_right_token_passes(client):
    assert client.get("/api/v1/probe/1", headers=auth()).json() == {"number": 1}


@pytest.mark.parametrize("headers", [{}, auth("wrong"), {"Authorization": TOKEN}])
def test_missing_or_wrong_token_is_401(client, headers):
    response = client.get("/api/v1/probe/1", headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "unauthorized"


@pytest.mark.parametrize(
    "method, path, status, code",
    [
        ("GET", "/nope", 404, "not_found"),
        ("POST", "/health", 405, "method_not_allowed"),
        ("GET", "/api/v1/probe/abc", 422, "unprocessable_content"),
        ("GET", "/api/v1/boom", 500, "internal_server_error"),
    ],
)
def test_errors_share_one_format(client, method, path, status, code):
    response = client.request(method, path, headers=auth())
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert "secret detail" not in response.text
    assert "abc" not in response.json()["error"]["message"]


@pytest.mark.parametrize("token", ["", "   "])
def test_app_refuses_to_start_without_token(monkeypatch, token):
    monkeypatch.setenv("FANGERGATE_API_TOKEN", token)
    with pytest.raises(RuntimeError):
        create_app()
