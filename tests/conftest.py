import pytest

from fangergate.service import github


@pytest.fixture(autouse=True)
def database(monkeypatch, tmp_path):
    monkeypatch.setenv("FANGERGATE_DB", str(tmp_path / "test.db"))
    # The semantic check is tested on its own, with a fake client.
    monkeypatch.setenv("FANGERGATE_LLM_PROVIDER", "off")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def offline(*args):
        raise github.RunError("could not reach GitHub")

    monkeypatch.setattr(github, "fetch_pr_commits", offline)
