"""pytest configuration that stops existing tests from being collected.

Settings are read, never applied: the file lists of both versions are compared
against the files of the pull request's head.
"""

import configparser
import posixpath
import shlex
import tomllib
from collections.abc import Iterable
from fnmatch import fnmatch

# file name -> ini section; None for the TOML ones
_SECTIONS = {
    "pytest.ini": "pytest", ".pytest.ini": "pytest", "tox.ini": "pytest",
    "setup.cfg": "tool:pytest", "pytest.toml": None, ".pytest.toml": None,
    "pyproject.toml": None,
}  # fmt: skip
CONFIG_FILES = frozenset(_SECTIONS)
_DEFAULT = {
    "python_files": ["test_*.py", "*_test.py"],
    "python_classes": ["Test"],
    "python_functions": ["test"],
    "norecursedirs": ["*.egg", ".*", "_darcs", "build", "CVS", "dist", "node_modules", "venv"],
}
# addopts options that leave tests out; True when they take a value.
_DESELECT = {
    "-k": True, "-m": True, "-p": True, "--deselect": True, "--ignore": True,
    "--ignore-glob": True, "--confcutdir": True, "--collect-only": False,
    "--co": False, "--noconftest": False, "--last-failed": False, "--lf": False,
}  # fmt: skip


def narrowed(
    path: str, base: bytes | None, head: bytes | None, tree: Iterable[str]
) -> list[tuple[str, int]]:
    """(evidence, line) for each way the new settings collect less.

    Raises ValueError when a file cannot be parsed.
    """
    name = posixpath.basename(path)
    old, new = _settings(name, base), _settings(name, head)
    if old == new:
        return []
    folder = posixpath.dirname(path)
    found = []
    inside = [p for p in tree if p.startswith(f"{folder}/" if folder else "")]
    lost = sorted(
        p for p in inside
        if _collected(p, folder, old) and not _collected(p, folder, new)
    )  # fmt: skip
    if lost:
        keys = ("testpaths", "python_files", "norecursedirs")
        key = next((k for k in keys if old.get(k) != new.get(k)), "testpaths")
        evidence = f"{len(lost)} test files are no longer collected, such as {lost[0]}"
        found.append((evidence, _line(head, key)))
    for option in sorted(_deselecting(new) - _deselecting(old)):
        found.append((f"addopts now has {option}", _line(head, "addopts")))
    for key in ("python_classes", "python_functions"):
        after = new.get(key, _DEFAULT[key])
        for pattern in old.get(key, _DEFAULT[key]):
            if not any(pattern == p or pattern.startswith(p) for p in after):
                evidence = f"{key} no longer matches {pattern}"
                found.append((evidence, _line(head, key)))
    return found


def _settings(name: str, content: bytes | None) -> dict[str, list[str]]:
    if content is None:
        return {}
    text = content.decode("utf-8-sig")
    section = _SECTIONS[name]
    try:
        if section is None:
            data = tomllib.loads(text)
            if name == "pyproject.toml":
                data = data.get("tool", {}).get("pytest", {})
                data = data.get("ini_options", data)
            else:
                data = data.get("pytest", {})
        else:
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            parser.read_string(text)
            data = dict(parser[section]) if parser.has_section(section) else {}
        return {
            key: [str(v) for v in value] if isinstance(value, list) else shlex.split(str(value))
            for key, value in data.items()
        }
    except (configparser.Error, tomllib.TOMLDecodeError, AttributeError) as error:
        raise ValueError("configuration cannot be parsed") from error


def _collected(path: str, folder: str, settings: dict) -> bool:
    relative = path[len(folder) + 1 :] if folder else path
    *parents, base = relative.split("/")
    if not any(fnmatch(base, p) for p in settings.get("python_files", _DEFAULT["python_files"])):
        return False
    skipped = settings.get("norecursedirs", _DEFAULT["norecursedirs"])
    if any(fnmatch(part, pattern) for part in parents for pattern in skipped):
        return False
    roots = [posixpath.normpath(r) for r in settings.get("testpaths", [])]
    return not roots or any(
        root == "." or fnmatch(relative, root) or fnmatch(relative, f"{root}/*")
        for root in roots
    )


def _deselecting(settings: dict) -> set[str]:
    found = set()
    tokens = iter(settings.get("addopts", []))
    for token in tokens:
        option, _, value = token.partition("=")
        if token[:2] in ("-k", "-m", "-p") and len(token) > 2:
            option, value = token[:2], token[2:]
        if option in _DESELECT:
            if _DESELECT[option] and not value:
                value = next(tokens, "")
            # Other plugins turned off do not drop tests.
            if option != "-p" or value == "no:python":
                found.add(f"{option} {value}".strip())
        elif not token.startswith("-") and ("/" in token or token.endswith(".py")):
            found.add(token)
    return found


def _line(content: bytes | None, key: str) -> int:
    for number, line in enumerate((content or b"").splitlines(), 1):
        if line.strip().startswith(key.encode()):
            return number
    return 0
