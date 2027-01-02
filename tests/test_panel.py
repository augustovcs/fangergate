import pytest
from fastapi.testclient import TestClient

from fangergate.api.app import create_app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("FANGERGATE_API_TOKEN", "t")
    return TestClient(create_app())


@pytest.mark.parametrize("path", ["/", "/panel/app.js", "/panel/style.css"])
def test_panel_is_public_and_locked_down(client, path):
    response = client.get(path)
    assert response.status_code == 200
    policy = response.headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy
    assert "script-src 'self';" in policy
    assert "unsafe" not in policy
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_script_never_parses_html(client):
    script = client.get("/panel/app.js").text
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in script


def test_favicon_is_served_and_allowed_by_the_policy(monkeypatch):
    monkeypatch.setenv("FANGERGATE_API_TOKEN", "t")
    response = TestClient(create_app()).get("/panel/favicon.png")
    assert response.headers["content-type"] == "image/png"
    assert "img-src 'self'" in response.headers["Content-Security-Policy"]
