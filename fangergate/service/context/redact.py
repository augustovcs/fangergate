"""No secret gitleaks recognises leaves the context package."""

from fangergate.checks import secrets
from fangergate.service.views import redact


def redactor(texts: list[str]):
    """Scan `texts` once and return what hides their secrets in any piece of them.

    Scan whole files, not excerpts: a private key is only recognised entire.
    Line numbers are kept.
    """
    found = secrets.find([text.encode() for text in texts if text])
    return lambda text: redact(text, found)
