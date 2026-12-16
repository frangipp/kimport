"""S-expression parser / serialiser for KiCad files.

Goal: read and rewrite ``.kicad_sym`` and ``.kicad_mod`` files and library tables
**without losing information**:

* numbers are kept as they are (strings), never converted to float;
* quoted strings (:class:`QStr`) are told apart from bare atoms (``str``), so
  that both are written back the same way;
* unknown elements are kept, whatever they contain.

A node is a Python ``list`` whose first element is usually the node name (an
atom), for example ``["property", QStr("Reference"), QStr("U"), ...]``.
"""

from __future__ import annotations

from typing import Iterator, List, Optional, Union

__all__ = [
    "QStr",
    "Node",
    "SExprError",
    "parse",
    "parse_file",
    "dumps",
    "head",
    "find",
    "find_all",
    "get_value",
    "set_value",
]


class QStr(str):
    """String that was (and will be written back) between quotes."""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"QStr({str.__repr__(self)})"


Atom = Union[str, QStr]
Node = List[Union[Atom, "Node"]]


class SExprError(ValueError):
    """Invalid S-expression file."""


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}
_DELIMS = set('()"') | set(" \t\r\n")


def _tokenize(text: str) -> Iterator[Union[str, QStr]]:
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "(" or c == ")":
            yield c  # parentheses: bare str of length 1
            i += 1
        elif c == '"':
            i += 1
            buf = []
            while True:
                if i >= n:
                    raise SExprError("unterminated string")
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    buf.append(_ESCAPES.get(nxt, "\\" + nxt))
                    i += 2
                elif c == '"':
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            yield QStr("".join(buf))
        else:
            j = i
            while j < n and text[j] not in _DELIMS:
                j += 1
            yield _Atom(text[i:j])
            i = j


class _Atom(str):
    """Internal marker to tell a ``(`` atom from a parenthesis."""

    __slots__ = ()


def parse(text: str) -> Node:
    """Parse a text holding **one** root S-expression."""
    if text.startswith("\ufeff"):
        text = text[1:]
    stack: List[Node] = []
    root: Optional[Node] = None
    for tok in _tokenize(text):
        if type(tok) is str and tok == "(":
            stack.append([])
        elif type(tok) is str and tok == ")":
            if not stack:
                raise SExprError("unexpected closing parenthesis")
            node = stack.pop()
            if stack:
                stack[-1].append(node)
            elif root is None:
                root = node
            else:
                raise SExprError("several root expressions")
        else:
            if not stack:
                raise SExprError(f"atom outside an expression: {tok!r}")
            stack[-1].append(tok if isinstance(tok, QStr) else str(tok))
    if stack:
        raise SExprError("unclosed parenthesis")
    if root is None:
        raise SExprError("no expression found")
    return root


def parse_file(path) -> Node:
    with open(path, "r", encoding="utf-8", errors="strict") as f:
        return parse(f.read())


# --------------------------------------------------------------------------
# Serialisation
# --------------------------------------------------------------------------

def _quote(s: str) -> str:
    out = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{out}"'


def _atom(a) -> str:
    if isinstance(a, QStr):
        return _quote(a)
    s = str(a)
    if s == "" or any(ch in _DELIMS for ch in s):
        return _quote(s)
    return s


# Nodes KiCad writes on a single line even when they contain lists.
_INLINE = {"at", "xy", "start", "end", "mid", "center", "size", "offset", "xyz",
           "font", "justify", "stroke", "fill", "width", "type", "color", "layers",
           "drill", "rect_delta", "net", "uuid", "tstamp", "version", "generator",
           "generator_version", "name", "number", "length", "hide", "effects"}


def _is_simple(node: Node) -> bool:
    return all(not isinstance(x, list) for x in node)


def _dump(node: Node, indent: int, out: List[str]) -> None:
    pad = "\t" * indent
    name = node[0] if node and not isinstance(node[0], list) else None
    flat = _flat_len(node)
    if _is_simple(node) or flat <= 60 or (name in _INLINE and flat < 120):
        out.append(pad + _inline(node))
        return
    # The leading simple attributes stay on the opening line.
    parts = []
    i = 0
    while i < len(node) and not isinstance(node[i], list):
        parts.append(_atom(node[i]))
        i += 1
    out.append(pad + "(" + " ".join(parts))
    for child in node[i:]:
        if isinstance(child, list):
            _dump(child, indent + 1, out)
        else:
            out.append("\t" * (indent + 1) + _atom(child))
    out.append(pad + ")")


def _inline(node: Node) -> str:
    return "(" + " ".join(_inline(x) if isinstance(x, list) else _atom(x) for x in node) + ")"


def _flat_len(node: Node) -> int:
    return len(_inline(node))


def dumps(node: Node) -> str:
    """Serialise a node in KiCad's format (indented with tabs)."""
    out: List[str] = []
    _dump(node, 0, out)
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------
# Navigation helpers
# --------------------------------------------------------------------------

def head(node) -> Optional[str]:
    if isinstance(node, list) and node and not isinstance(node[0], list):
        return str(node[0])
    return None


def find_all(node: Node, name: str) -> List[Node]:
    """Direct children whose head is ``name``."""
    return [c for c in node if isinstance(c, list) and head(c) == name]


def find(node: Node, name: str) -> Optional[Node]:
    for c in node:
        if isinstance(c, list) and head(c) == name:
            return c
    return None


def get_value(node: Node, name: str, default=None):
    """Value of the first ``(name value)`` child."""
    c = find(node, name)
    if c is None or len(c) < 2:
        return default
    return c[1]


def set_value(node: Node, name: str, value, quoted: bool = False) -> None:
    v = QStr(value) if quoted else value
    c = find(node, name)
    if c is None:
        node.append([name, v])
    elif len(c) < 2:
        c.append(v)
    else:
        c[1] = v
