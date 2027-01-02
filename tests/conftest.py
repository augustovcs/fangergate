import pytest


@pytest.fixture(autouse=True)
def database(monkeypatch, tmp_path):
    monkeypatch.setenv("FANGERGATE_DB", str(tmp_path / "test.db"))
