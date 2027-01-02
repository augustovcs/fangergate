import string

import pytest

from fangergate.checks import secrets
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile

# Built here so that no scanner takes this file for a leak.
TOKEN = "ghp_" + (string.ascii_letters + string.digits)[5:41]
LINE = f'token = "{TOKEN}"\n'.encode()


def change(head, base=None, path="config.py"):
    return Change(ChangedFile(path, "modified" if base else "added"), base, head)


def test_new_secret_is_violated_and_hidden():
    [found] = secrets.check([change(b"x = 1\n" + LINE)], [])
    assert (found.reason, found.file, found.line) == ("violated", "config.py", 2)
    assert TOKEN not in found.evidence


@pytest.mark.parametrize(
    "content, path",
    [
        (LINE.rstrip() + b"  # gitleaks:allow\n", "config.py"),
        (LINE, "node_modules/x/config.js"),
        (LINE, "package-lock.json"),
        (LINE, "main.go"),
        (LINE, "deploy.sh"),
        (LINE, "../../etc/x"),
    ],
)
def test_the_repository_cannot_hide_it(content, path):
    ignore = change(b'[allowlist]\nregexes=[".*"]\n', path=".gitleaks.toml")
    assert secrets.check([change(content, path=path), ignore], [])


def test_secret_removed_by_a_later_commit_is_still_reported():
    [found] = secrets.check([change(b"x = 1\n")], [("config.py", LINE)])
    assert "earlier commit" in found.evidence


def test_secret_that_was_already_there_is_not_new():
    assert secrets.check([change(LINE + b"x\n", base=LINE)], [("config.py", LINE)]) == []


def test_unread_content_is_not_verifiable():
    big = Change(ChangedFile("big", "added"), unreadable="file larger than 5 MiB")
    assert [v.reason for v in secrets.check([big], [("old", None)])] == [
        "not_verifiable",
        "not_verifiable",
    ]


def test_clean_change_passes():
    assert secrets.check([change(b"x = 1\n")], []) == []
