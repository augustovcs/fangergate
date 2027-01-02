"""What the LLM stage reads about a pull request, taken from its bare clone.

`build_context` gives the parts sent with every review; `RepoTools` lets the
model read more, within limits. All of it is untrusted data, redacted here.
"""

from fangergate.service.context.build import build_context
from fangergate.service.context.tools import RepoTools

__all__ = ["RepoTools", "build_context"]
