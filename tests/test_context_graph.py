import sqlite3

import pytest
from context_repo import commit, make

from fangergate.service.context import graph
from fangergate.service.context.parse import parse

SAMPLES = {
    "a.py": "from pkg.b import f\nclass C:\n    def m(self):\n        f()\n",
    "a.js": "import {f} from './b'\nclass C { m() { f() } }\n",
    "a.ts": "import {f} from './b'\nconst m = (): void => { f() }\n",
    "a.tsx": "import {f} from './b'\nfunction C() { f(); return <p/> }\n",
    "a.go": 'package p\nimport "x/pkg/b"\nfunc m() { b.f() }\n',
    "A.java": "import pkg.b;\nclass C { void m() { f(); } }\n",
    "a.cs": "using Pkg.B;\nclass C { void m() { f(); } }\n",
    "a.rs": "use crate::pkg::b;\nfn m() { b::f(); }\n",
    "a.c": '#include "pkg/b.h"\nvoid m(void) { f(); }\n',
    "a.cpp": '#include "pkg/b.h"\nclass C { void m() { f(); } };\n',
    "a.rb": "require_relative 'b'\nclass C\n  def m\n    f()\n  end\nend\n",
    "a.php": "<?php\nuse Pkg\\B;\nfunction m() { f(); }\n",
}


@pytest.mark.parametrize("path", SAMPLES)
def test_reads_definitions_imports_and_calls_of_each_language(path):
    symbols, imports, calls = parse(path, SAMPLES[path].encode())
    assert {"m", "C"} & {name for _, name, _, _ in symbols}
    assert any("b" in module.lower() for module in imports)
    assert "f" in {name for name, _ in calls}


def test_hostile_or_broken_source_does_not_raise():
    assert parse("x.py", b"(" * 100_000)
    assert parse("x.js", b"\xff\xfe {{{")


def test_relates_files_by_import_call_and_test(tmp_path):
    sha = make(
        tmp_path / "r",
        {
            "src/shop/order.py": "def total(x):\n    return x\n",
            "src/shop/cart.py": "from .order import total\ndef pay():\n    total(1)\n",
            "tests/test_order.py": "from shop.order import total\ndef test_total():\n    total(1)\n",
            "web/b.ts": "export function go() {}\n",
            "web/a.ts": "import {go} from './b'\ngo()\n",
        },
    )
    built, _ = graph.base_graph(str(tmp_path / "r"), sha)
    order = "src/shop/order.py"
    assert {e.src for e in built.into(order, "imports")} == {"src/shop/cart.py", "tests/test_order.py"}
    assert {(e.src, e.name) for e in built.into(order, "calls")} >= {("src/shop/cart.py", "total")}
    assert [e.src for e in built.into(order, "tests")] == ["tests/test_order.py"]
    assert [e.dst for e in built.out("web/a.ts", "imports")] == ["web/b.ts"]


def test_only_changed_files_are_parsed_again_and_head_is_overlaid(tmp_path):
    directory = tmp_path / "r"
    base = make(directory, {"a.py": "def a():\n    pass\n", "b.py": "def b():\n    pass\n"})
    where = str(directory)
    assert graph.base_graph(where, base)[1] == ["a.py", "b.py"]
    assert graph.base_graph(where, base)[1] == []

    head = commit(directory, {"a.py": "def renamed():\n    pass\n", "b.py": None})
    built = graph.head_graph(where, graph.base_graph(where, base)[0], base, head)
    assert list(built.files) == ["a.py"]
    assert built.files["a.py"].symbols[0][1] == "renamed"

    assert graph.base_graph(where, head)[1] == ["a.py"]
    with sqlite3.connect(graph.cache_path(where)) as db:
        assert db.execute("SELECT name FROM symbols").fetchall() == [("renamed",)]


def imported(files: dict[str, tuple]) -> graph.Graph:
    """A graph from {path: (imports, calls, defined names)}, without a repository."""
    return graph.Graph(
        {
            path: graph.File(
                symbols=[("function", name, 1, 1) for name in defined],
                imports=list(imports),
                calls=[(name, 1) for name in calls],
            )
            for path, (imports, calls, defined) in files.items()
        }
    )


@pytest.mark.parametrize(
    "source, module, others, expected",
    [
        # ESM names the emitted file; a missing module is not its folder's index
        ("src/a.ts", "./b.js", ["src/b.ts"], ["src/b.ts"]),
        ("src/a.ts", "./gone", ["src/index.ts"], []),
        ("src/a.ts", "./b", ["other/src/b.ts"], []),
        # never across languages
        ("cli/a.rs", "crate::constants::X", ["web/constants.ts"], []),
        # the standard library is not a file deep inside a package
        ("pkg/a.py", "json", ["pkg/io/__init__.py", "pkg/io/json.py"], []),
        ("pkg/a.py", "lib.x", ["src/lib/__init__.py", "src/lib/x.py"], ["src/lib/x.py"]),
        # of several files of one name, the closest
        ("a/test/t.rb", "helper", ["a/test/helper.rb", "b/test/helper.rb"], ["a/test/helper.rb"]),
        ("a/x.c", "gone/y.h", ["gone.c"], []),
        # `mod x;` outside mod.rs, lib.rs and main.rs
        ("src/a.rs", "./b", ["src/a/b.rs"], ["src/a/b.rs"]),
        ("one/src/a.rs", "crate::b::X", ["one/src/lib.rs", "two/src/b.rs"], []),
    ],
)
def test_resolves_a_module_only_to_files_it_can_mean(source, module, others, expected):
    built = imported({path: ((), (), ()) for path in [source, *others]})
    assert built.resolve(source, module) == expected


def test_a_go_import_follows_go_mod(tmp_path):
    sha = make(
        tmp_path / "r",
        {
            "go.mod": "module example.com/app\n",
            "api/go.mod": "module example.com/api\n",
            "api/errors/e.go": "package errors\n",
            "util/errors/e.go": "package errors\n",
            "util/errors/e_test.go": "package errors\n",
            "main.go": 'package main\nimport (\n"errors"\n"example.com/api/errors"\n'
            '"example.com/app/util/errors"\n"github.com/x/errors"\n)\n',
        },
    )
    built, _ = graph.base_graph(str(tmp_path / "r"), sha)
    assert [e.dst for e in built.out("main.go", "imports")] == ["api/errors/e.go", "util/errors/e.go"]


def test_calls_stay_within_a_language_and_test_names_are_specific():
    built = imported(
        {
            "a.rb": ((), ["boom"], ()),
            "web/b.js": ((), (), ["boom"]),
            "tests/__init__.py": ((), (), ()),
            "app/__init__.py": ((), (), ()),
            "shop/tests/test_utils.py": ((), (), ()),
            "shop/utils.py": ((), (), ()),
            "mail/utils.py": ((), (), ()),
        }
    )
    assert [(e.src, e.dst) for e in built.edges] == [("shop/tests/test_utils.py", "shop/utils.py")]


def test_a_changed_file_past_the_cap_is_in_the_head_graph(tmp_path, monkeypatch):
    monkeypatch.setattr(graph._sources, "__defaults__", (1,))
    directory = tmp_path / "r"
    base = make(directory, {"a.py": "def a():\n    pass\n", "z.py": "def z():\n    pass\n"})
    head = commit(directory, {"z.py": "def z2():\n    pass\n"})
    built = graph.head_graph(str(directory), graph.base_graph(str(directory), base)[0], base, head)
    assert list(built.files) == ["a.py", "z.py"]
    assert built.files["z.py"].symbols[0][1] == "z2"


@pytest.mark.parametrize(
    "path, source, expected",
    [
        ("a.go", "package p\nfunc m() { sets.New[string](); sets.New[map[string]int](1) }\n", "New"),
        ("a.rb", "def m\n  x.empty?\nend\n", "empty?"),
        ("a.py", "def m():\n    super().save()\n", "save"),
    ],
)
def test_names_what_is_called(path, source, expected):
    assert {name for name, _ in parse(path, source.encode())[2]} == {expected}
