import pytest

from fangergate.checks import tests
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile

TEST = "tests/test_cart.py"
CART = "def total():\n    return 1\n\ndef tax():\n    return 2\n"
TAX_ONLY = "def tax():\n    return 2\n"


def deleted(path, content):
    return Change(ChangedFile(path, "deleted"), base=content.encode())


def modified(path, base, head):
    return Change(ChangedFile(path, "modified"), base.encode(), head.encode())


def added(path, content):
    return Change(ChangedFile(path, "added"), head=content.encode())


def verdict(test, *code, kept=("shop/__init__.py", "shop/db.py")):
    """Delete the test file and apply `code`; True when the deletion is accepted."""
    changes = [deleted(TEST, test), *code]
    head = {c.file.path for c in code if c.file.change != "deleted"} | set(kept)
    touched = {c.file.old_path or c.file.path for c in code}
    head -= touched - {c.file.path for c in code if c.file.change != "deleted"}
    return tests.check(changes, frozenset(head)) == []


def test_of(line, imports="from shop.cart import total", params=""):
    return f"import pytest\n{imports}\n\ndef test_a({params}):\n    {line}\n"


test_of.__test__ = False
NO_CART = deleted("shop/cart.py", CART)
NO_TOTAL = modified("shop/cart.py", CART, TAX_ONLY)


@pytest.mark.parametrize(
    "test, code",
    [
        (test_of("assert total() == 1"), NO_CART),
        (test_of("assert total() == 1"), NO_TOTAL),
        (test_of("assert shop.cart.total()", "import shop.cart"), NO_CART),
        (test_of("assert cart.total()", "from shop import cart"), NO_TOTAL),
        (test_of("assert total()", "from ..shop.cart import total"), NO_CART),
        (
            "def test_a(tmp_path, monkeypatch):\n    from shop.cart import total\n"
            "    assert total()\n",
            NO_CART,
        ),
        (test_of("with pytest.raises(KeyError): total()"), NO_TOTAL),
        (
            "from unittest import TestCase\nfrom shop.cart import total\n"
            "class TestCart(TestCase):\n    def test_a(self):\n"
            "        self.assertEqual(total(), 1)\n",
            NO_CART,
        ),
    ],
)
def test_removed_with_its_code(test, code):
    assert verdict(test, code)


def test_src_layout():
    test = test_of("assert total()")
    assert verdict(test, deleted("src/shop/cart.py", CART), kept=("src/shop/db.py",))


def test_unrelated_removal_does_not_excuse_it():
    unrelated = deleted("shop/legacy.py", "def old():\n    pass\n")
    assert not verdict(test_of("assert total()"), unrelated)
    other = modified("shop/cart.py", CART, "def total():\n    return 1\n")
    assert not verdict(test_of("assert total()"), other)


# Each of these also removes what the test imports; something else keeps it alive.
@pytest.mark.parametrize(
    "test",
    [
        test_of("assert total() and connect()", "from shop.cart import total\nfrom shop.db import connect"),
        test_of("assert client.get('/cart') and total", params="client"),
        test_of("assert helper(total)") + "\ndef helper(x):\n    return x\n",
        test_of("assert LIVE != total") + "\nLIVE = 1\n",
        test_of("mock.patch('shop.db.connect'); total()", "import mock\nfrom shop.cart import total"),
        test_of("subprocess.run(['x']); total()", "import subprocess\nfrom shop.cart import total"),
        test_of("requests.get(total)", "import requests\nfrom shop.cart import total"),
        test_of("getattr(total, 'x')"),
        test_of("connect(total)", "from shop.cart import total\nfrom backend.db import connect"),
        "import pytest\nfrom shop.cart import total\n@pytest.mark.usefixtures('db')\ndef test_a():\n    total()\n",
        "from shop.cart import total\nclass TestA:\n    def setup_method(self):\n        pass\n    def test_a(self):\n        total()\n",
        test_of("total()", "from shop.cart import *"),
        test_of("assert True"),
    ],
)
def test_doubt_still_fails(test):
    assert not verdict(test, NO_CART)


@pytest.mark.parametrize(
    "code",
    [
        # renamed with the same body, moved to another module, still bound
        [modified("shop/cart.py", CART, CART.replace("def total", "def amount"))],
        [NO_TOTAL, added("shop/sum.py", "def total():\n    return 9\n")],
        [NO_CART, added("shop/sum.py", "def amount():\n    return 1\n")],
        [modified("shop/cart.py", CART, TAX_ONLY + "from shop.db import total\n")],
        [modified("shop/cart.py", CART, TAX_ONLY + "total = tax\n")],
        [modified("shop/cart.py", CART, "from shop.db import *\n")],
        [modified("shop/cart.py", CART, TAX_ONLY + "def __getattr__(n):\n    return tax\n")],
        [modified("shop/cart.py", CART, "def (")],
        [Change(ChangedFile("shop/basket.py", "renamed", "shop/cart.py"), CART.encode(), CART.encode())],
        [],
    ],
)
def test_code_that_is_still_there_fails(code):
    kept = ("shop/__init__.py", "shop/db.py") + (() if code else ("shop/cart.py",))
    assert not verdict(test_of("assert total()"), *code, kept=kept)


def test_module_replaced_by_a_package_is_still_there():
    package = added("shop/cart/__init__.py", "x = 1\n")
    assert not verdict(test_of("assert total()"), NO_CART, package)


def test_using_the_module_itself_while_it_exists_fails():
    assert not verdict(test_of("assert cart", "from shop import cart"), NO_TOTAL)
