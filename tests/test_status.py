import io
import json
import urllib.error
import urllib.request

import pytest

from fangergate.domain.run import Run, Status
from fangergate.service.status import publish_status

RUN = Run(
    "r1", "https://github.com/octo/repo/pull/7", "default", Status.DONE, "now",
    head_sha="b" * 40, dedup_key="k", result="failed",
)  # fmt: skip


@pytest.fixture
def sent(monkeypatch):
    requests = []

    def urlopen(request, timeout):
        requests.append(request)
        return io.BytesIO()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.delenv("FANGERGATE_PUBLISH_STATUS", raising=False)
    return requests


def test_nothing_is_sent_by_default(sent):
    publish_status(RUN)
    assert sent == []


def test_enabled_sends_the_result_on_the_head(sent, monkeypatch):
    monkeypatch.setenv("FANGERGATE_PUBLISH_STATUS", "1")
    publish_status(RUN)
    assert sent[0].full_url.endswith(f"/repos/octo/repo/statuses/{'b' * 40}")
    assert json.loads(sent[0].data)["state"] == "failure"


def test_manual_runs_are_not_published(sent, monkeypatch):
    monkeypatch.setenv("FANGERGATE_PUBLISH_STATUS", "1")
    publish_status(Run("r", RUN.pr_url, "default", Status.DONE, "now", result="passed"))
    assert sent == []


def test_publish_failure_is_swallowed_and_hides_the_token(monkeypatch, caplog):
    def urlopen(request, timeout):
        raise urllib.error.URLError("tok")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setenv("FANGERGATE_PUBLISH_STATUS", "1")
    publish_status(RUN)
    assert "not published" in caplog.text and "tok\n" not in caplog.text
