"""Definitions, imports and calls of one source file, with tree-sitter.

One walker and a table of node types per language, instead of a query file each.
A file that does not parse cleanly still yields what the parser could read.
"""

import re
from functools import cache
from pathlib import PurePosixPath

import tree_sitter_c
import tree_sitter_c_sharp
import tree_sitter_cpp
import tree_sitter_go
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_php
import tree_sitter_python
import tree_sitter_ruby
import tree_sitter_rust
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

MAX_SOURCE = 500_000  # bytes; larger files are generated or minified

_EXTENSIONS = {
    "py": "python", "js": "javascript", "jsx": "javascript", "mjs": "javascript",
    "cjs": "javascript", "ts": "typescript", "tsx": "tsx", "go": "go",
    "java": "java", "cs": "csharp", "rs": "rust", "c": "c", "h": "c", "cpp": "cpp",
    "cc": "cpp", "cxx": "cpp", "hpp": "cpp", "hh": "cpp", "rb": "ruby", "php": "php",
}  # fmt: skip
EXTENSIONS = frozenset(_EXTENSIONS)
_GRAMMARS = {
    "python": tree_sitter_python.language,
    "javascript": tree_sitter_javascript.language,
    "typescript": tree_sitter_typescript.language_typescript,
    "tsx": tree_sitter_typescript.language_tsx,
    "go": tree_sitter_go.language,
    "java": tree_sitter_java.language,
    "csharp": tree_sitter_c_sharp.language,
    "rust": tree_sitter_rust.language,
    "c": tree_sitter_c.language,
    "cpp": tree_sitter_cpp.language,
    "ruby": tree_sitter_ruby.language,
    "php": tree_sitter_php.language_php,
}

_DEFINITIONS = {
    # function-like
    "function_definition": "function",
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "function_item": "function",
    "method_definition": "function",
    "method_declaration": "function",
    "constructor_declaration": "function",
    "local_function_statement": "function",
    "method": "function",
    "singleton_method": "function",
    # types
    "class_definition": "class",
    "class_declaration": "class",
    "interface_declaration": "class",
    "struct_declaration": "class",
    "record_declaration": "class",
    "enum_declaration": "class",
    "trait_declaration": "class",
    "type_alias_declaration": "class",
    "type_spec": "class",
    "struct_item": "class",
    "enum_item": "class",
    "trait_item": "class",
    "class_specifier": "class",
    "struct_specifier": "class",
    "class": "class",
    "module": "class",
}
# The field of each call node that names what is called.
_CALLS = {
    "call": ("function", "method"),
    "call_expression": ("function",),
    "new_expression": ("constructor",),
    "method_invocation": ("name",),
    "invocation_expression": ("function",),
    "object_creation_expression": ("type",),
    "function_call_expression": ("function",),
    "member_call_expression": ("name",),
    "scoped_call_expression": ("name",),
}
_STRING = re.compile(r"""['"<]([^'"<>]+)['">]""")
_NAME = re.compile(r"\w+")
_RUBY_NAME = re.compile(r"\w+[?!]?")  # `empty?` and `empty` are different methods
_INDEX = re.compile(r"\[[^\[\]]*\]$")  # type arguments in `New[string]`, Go and Python
_GO_MODULE = re.compile(rb'^module\s+"?([^\s"]+)', re.M)


def language(path: str) -> str | None:
    return _EXTENSIONS.get(PurePosixPath(path).suffix[1:].lower())


@cache
def _grammar(name: str) -> Language:
    return Language(_GRAMMARS[name]())


def _text(node: Node | None) -> str:
    return "" if node is None else node.text.decode(errors="replace")


def _definition(node: Node) -> str:
    """Name of what `node` defines, "" when it defines nothing."""
    kind = node.type
    if kind == "variable_declarator":  # const name = () => {}
        value = node.child_by_field_name("value")
        if value is None or value.type not in ("arrow_function", "function_expression"):
            return ""
    elif kind not in _DEFINITIONS:
        return ""
    # `struct x` used as a type is not a definition.
    if kind in ("struct_specifier", "class_specifier") and not node.child_by_field_name("body"):
        return ""
    name = node.child_by_field_name("name")
    if name is None:  # C and C++ nest the name inside declarators
        name = node.child_by_field_name("declarator")
        while name is not None and name.child_by_field_name("declarator"):
            name = name.child_by_field_name("declarator")
    return _text(name)[:200]


def _imports(node: Node, lang: str) -> list[str]:
    kind = node.type
    if lang == "python":
        if kind == "import_statement":
            return [_text(n.child_by_field_name("name") or n) for n in node.named_children]
        if kind == "import_from_statement":
            module = _text(node.child_by_field_name("module_name"))
            names = [
                _text(n.child_by_field_name("name") or n)
                for n in node.children_by_field_name("name")
            ]
            dot = "" if module.endswith(".") else "."
            return [f"{module}{dot}{name}" for name in names] or [module]
    elif lang in ("javascript", "typescript", "tsx"):
        source = None
        if kind in ("import_statement", "export_statement"):
            source = node.child_by_field_name("source")
        elif kind == "call_expression":
            if _text(node.child_by_field_name("function")) in ("require", "import"):
                source = node.child_by_field_name("arguments")
        return _STRING.findall(_text(source))[:1]
    elif kind == "import_spec" and lang == "go":
        return _STRING.findall(_text(node.child_by_field_name("path")))
    elif kind == "import_declaration" and lang == "java":
        return [_text(n) for n in node.named_children if n.type != "asterisk"]
    elif kind == "using_directive" and lang == "csharp":
        return [_text(node.named_children[-1])] if node.named_children else []
    elif lang == "rust":
        if kind == "mod_item" and not node.child_by_field_name("body"):
            return ["./" + _text(node.child_by_field_name("name"))]
        if kind == "use_declaration":
            text = _text(node.child_by_field_name("argument"))
            prefix, brace, items = text.partition("{")
            if not brace:
                return [text.split(" as ")[0]]
            return [prefix + i.split(" as ")[0].strip() for i in items.strip("}").split(",")]
    elif kind == "preproc_include" and lang in ("c", "cpp"):
        return _STRING.findall(_text(node.child_by_field_name("path")))
    elif lang == "ruby" and kind == "call":
        method = _text(node.child_by_field_name("method"))
        if method in ("require", "require_relative"):
            found = _STRING.findall(_text(node.child_by_field_name("arguments")))[:1]
            return ["./" + f if method == "require_relative" else f for f in found]
    elif lang == "php":
        if kind == "namespace_use_clause":
            return [_text(node.named_children[0])]
        if kind.startswith(("require", "include")) and kind.endswith("expression"):
            return [f.lstrip("/") for f in _STRING.findall(_text(node))[:1]]
    return []


def parse(path: str, source: bytes) -> tuple[list, list, list]:
    """Return (symbols, imports, calls): (kind, name, start, end), module, (name, line)."""
    lang = language(path)
    symbols, imports, calls = [], [], []
    if PurePosixPath(path).name == "go.mod":  # the module path its imports start with
        return symbols, [m.decode(errors="replace") for m in _GO_MODULE.findall(source)[:1]], calls
    if lang is None or len(source) > MAX_SOURCE or b"\0" in source:
        return symbols, imports, calls
    stack = [Parser(_grammar(lang)).parse(source).root_node]
    while stack:  # no recursion: the tree of a hostile file may be very deep
        node = stack.pop()
        stack.extend(reversed(node.children))
        if not node.is_named:
            continue
        line = node.start_point[0] + 1
        # Ruby's `module` is also the root of a Python tree.
        if node.parent is not None and (name := _definition(node)):
            kind = _DEFINITIONS.get(node.type, "function")
            symbols.append((kind, name, line, node.end_point[0] + 1))
        imports += [m[:300] for m in _imports(node, lang) if m]
        for field in _CALLS.get(node.type, ()):
            called = node.child_by_field_name(field)
            if called is None and field == "type" and node.named_children:
                called = node.named_children[0]  # PHP's `new X`
            # The last word before any type arguments: a.b.run<T> is "run".
            text = _text(called).split("<")[0][-200:]
            while (bare := _INDEX.sub("", text)) != text:
                text = bare
            words = (_RUBY_NAME if lang == "ruby" else _NAME).findall(text)
            if words and words[-1] != "super":  # the parent's method, not one named super
                calls.append((words[-1], line))
                break
    return symbols, imports, calls
