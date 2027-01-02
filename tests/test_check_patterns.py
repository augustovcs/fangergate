import pytest

from fangergate.checks import patterns
from fangergate.domain.rule import Change
from fangergate.domain.run import ChangedFile


def change(head, base=None, path="app.py"):
    file = ChangedFile(path, "modified" if base else "added")
    return Change(file, base and base.encode(), head.encode())


def found(*changes):
    return sorted(
        (v.file, v.line, v.reason, v.evidence.split(":")[0].split()[-1])
        for v in patterns.check(list(changes))
    )


PYTHON = """\
eval(data)
subprocess.run(cmd, shell=True)
os.system(cmd)
pickle.loads(data)
yaml.load(data)
requests.get(url, verify=False)
jwt.decode(t, k, options={"verify_signature": False})
hashlib.md5(data)
db.execute(f"select * from t where id = {x}")
tempfile.mktemp()
"""
SCRIPT = """\
eval(data);
el.innerHTML = data;
cp.exec(`rm ${name}`);
const o = {rejectUnauthorized: false};
"""


def test_every_python_rule_fires():
    assert [v[1] for v in found(change(PYTHON))] == list(range(1, 11))


def test_safe_python_passes():
    safe = (
        "yaml.load(d, Loader=yaml.SafeLoader)\nsubprocess.run(['ls'])\n"
        "db.execute('select ?', (x,))\nhashlib.md5(d, usedforsecurity=False)\n"
    )
    assert found(change(safe)) == []


@pytest.mark.parametrize("path", ["a.js", "a.ts"])
def test_javascript_and_typescript_rules(path):
    assert [v[1] for v in found(change(SCRIPT, path=path))] == [1, 2, 3, 4]


@pytest.mark.parametrize(
    "path", ["app.py", "tests/test_app.py", "node_modules/a.py", "vendor/a.py"]
)
def test_the_repository_cannot_hide_a_finding(path):
    ignore = change("*\n", path=".semgrepignore")
    assert found(ignore, change("eval(data)  # nosemgrep\n", path=path))


def test_only_what_the_pull_request_adds():
    old = "eval(data)\n"
    assert found(change("x = 1\n" + old, base=old)) == []
    assert [v[1] for v in found(change(old + old, base=old))] == [2]


@pytest.mark.parametrize(
    "head, path",
    [
        ("def (:\n", "app.py"),
        ("function ( {{{\n", "a.js"),
        ("const = = ;\n", "a.ts"),
    ],
)
def test_what_cannot_be_analysed_is_not_verifiable(head, path):
    assert [v[2] for v in found(change(head, path=path))] == ["not_verifiable"]


@pytest.mark.parametrize(
    "head, path",
    [
        ("const a = <p>hi</p>;\n", "a.jsx"),
        ("const a = (x: number) => <p>{x}</p>;\n", "a.tsx"),
        ("export default 1;\n", "a.mjs"),
        ("match x:\n    case [a, *_] if (n := a): pass\ntype T[U] = list[U]\n", "a.py"),
    ],
)
def test_modern_syntax_is_analysed(head, path):
    assert found(change(head, path=path)) == []


@pytest.mark.parametrize("path", ["main.go", "run.sh", "App.java"])
def test_languages_without_rules_are_left_alone(path):
    assert found(change("eval(data)\n", path=path)) == []


def test_documents_are_not_code():
    assert found(change("eval(data)\n", path="README.md")) == []
