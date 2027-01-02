import sqlite3

from context_repo import commit, make

from fangergate.service import ledger
from fangergate.service.context import build_context, rag

SECRET = "ghp_" + "x8Kq2mVn5rTz7wLc4bHd9sJf3gYp6aRe1uOi"


def embedder(sent: list):
    """One axis for money, one for the rest: enough to rank."""

    def embed(text):
        sent.append(text)
        money = float("price" in text.lower())
        return [money, 1 - money] + [0.0] * (rag.DIMENSIONS - 2), 10

    return embed


def test_retrieves_the_closest_base_code_redacted_and_counted(tmp_path):
    directory = tmp_path / "r"
    base = make(
        directory,
        {
            "app/cart.py": "def add(item):\n    return item\n",
            "billing/money.py": f"KEY = '{SECRET}'\ndef price(x):\n    return x\n",
            "app/new.py": "def go():\n    pass\n",
        },
    )
    head = commit(directory, {"app/new.py": "def go():\n    return price(1)\n"})
    sent: list = []
    context = build_context(str(directory), base, head, "price", [], "", embedder(sent))
    found = [p for p in context.parts if p.kind == "rag"]
    assert found[0].path == "billing/money.py" and found[0].start_line == 1
    assert "app/new.py" not in {p.path for p in found}
    assert SECRET not in "".join(sent) + "".join(p.text for p in found)
    with sqlite3.connect(ledger._path()) as db:
        roles = db.execute("SELECT role, status, cost > 0 FROM llm_calls").fetchall()
    assert roles == [("embedding", "ok", 1)] * len(sent)

    # Nothing changed in the base: only the query is embedded again.
    again: list = []
    build_context(str(directory), base, head, "price", [], "", embedder(again))
    assert len(again) == 1


def test_an_exhausted_budget_leaves_retrieval_out(tmp_path, monkeypatch):
    directory = tmp_path / "r"
    base = make(directory, {"a.py": "def a():\n    pass\n", "b.py": "x = 1\n"})
    head = commit(directory, {"b.py": "x = 2\n"})
    monkeypatch.setattr(ledger, "MAX_PER_DAY", 0.0)
    sent: list = []
    context = build_context(str(directory), base, head, "", [], "", embedder(sent))
    assert not sent and "retrieval: the cost cap would be passed" in context.omitted
