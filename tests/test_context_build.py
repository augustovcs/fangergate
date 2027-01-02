import subprocess

import pytest
from context_repo import commit, git, make

from fangergate.service.context import RepoTools, build_context
from fangergate.service.context import tools as tools_module

# Fake, assembled at run time so no scanner reads it here.
SECRET = "ghp_" + "x8Kq2mVn5rTz7wLc4bHd9sJf3gYp6aRe1uOi"


@pytest.fixture
def pr(tmp_path):
    directory = tmp_path / "r"
    base = make(
        directory,
        {
            "README.md": "# Shop\n",
            "shop/order.py": "def total(x):\n    return x\n",
            "shop/cart.py": "from shop.order import total\n\ndef pay():\n    return total(1)\n",
            "tests/test_order.py": "from shop.order import total\n\ndef test_total():\n    assert total(1) == 1\n",
        },
    )
    head = commit(
        directory,
        {"shop/order.py": f"TOKEN = '{SECRET}'\ndef total(x):\n    return x * 2\n"},
    )
    return str(directory), base, head


def test_context_holds_what_a_review_needs_in_priority_order(pr):
    where, base, head = pr
    context = build_context(where, base, head, f"doubles, {SECRET}", ["change"], "be strict")
    found = [(p.kind, p.path) for p in context.parts]
    assert found == [
        ("note", ""),
        ("doc", ""),
        ("doc", ""),
        ("diff", "shop/order.py"),
        ("file", "shop/order.py"),
        ("test", "tests/test_order.py"),
        ("usage", "shop/cart.py"),
        ("graph", ""),
        ("doc", "README.md"),
    ]
    text = "\n".join(p.text for p in context.parts)
    assert SECRET not in text
    changed = context.parts[4]
    assert changed.start_line == 1 and "return x * 2" in changed.text.splitlines()[2]
    assert "symbols touched: total" in context.parts[-2].text


def test_works_on_a_blobless_bare_clone(pr, tmp_path):
    where, base, head = pr
    git(where, "config", "uploadpack.allowFilter", "true")
    git(where, "config", "uploadpack.allowAnySHA1InWant", "true")
    bare = str(tmp_path / "bare")
    url = (tmp_path / "r").as_uri()
    subprocess.run(
        ["git", "clone", "-q", "--bare", "--filter=blob:none", url, bare], check=True
    )
    assert any(p.kind == "test" for p in build_context(bare, base, head, "", [], "").parts)
    assert "shop/cart.py:" in RepoTools(bare, base, head).grep("total")


def test_tools_read_only_the_commit_and_stop_at_the_limit(pr, monkeypatch):
    tools = RepoTools(*pr)
    read = tools.call("read_file", {"path": "shop/order.py", "start": 1, "end": 2})
    assert "2: def total(x):" in read and "3:" not in read and SECRET not in read
    found = tools.call("grep", {"pattern": "TOKEN|total"})
    assert "shop/cart.py:4:" in found and SECRET not in found
    assert tools.call("grep", {"pattern": "--help"}) == "no matches"
    assert tools.call("grep", {"pattern": "("}) == "error: invalid pattern"
    assert tools.call("read_file", {"path": "../../etc/passwd"}) == "error: no such file"
    assert "imported by: shop/cart.py" in tools.call("neighbors", {"path": "shop/order.py"})
    assert tools.call("neighbors", {"other": 1}) == "error: invalid arguments"
    monkeypatch.setattr(tools_module, "MAX_CALLS", tools.calls)
    assert "limit" in tools.call("grep", {"pattern": "total"})
