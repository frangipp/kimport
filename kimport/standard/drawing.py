"""Writes positions, texts and lines in a symbol or a footprint."""

from __future__ import annotations

from typing import List, Optional

from kimport.kicad import geometry as geo
from kimport.kicad.geometry import fmt
from kimport.kicad.sexpr import Node, QStr, find, find_all, head


def set_at(node: Node, x: float, y: float, angle: float = 0) -> None:
    at = ["at", fmt(x), fmt(y), fmt(angle)]
    old = find(node, "at")
    if old is None:
        node.insert(3, at)
    else:
        old[:] = at


def _effects(node: Node) -> Node:
    e = find(node, "effects")
    if e is None:
        e = ["effects"]
        node.append(e)
    return e


def set_font(node: Node, size: float, thickness: Optional[float] = None) -> None:
    font = ["font", ["size", fmt(size), fmt(size)]]
    if thickness is not None:
        font.append(["thickness", fmt(thickness)])
    e = _effects(node)
    old = find(e, "font")
    if old is None:
        e.insert(1, font)
    elif [float(v) for v in (find(old, "size") or [])[1:]] != [size, size] or len(old) != len(font):
        old[:] = font


def justify(node: Node, *how: str) -> None:
    e = _effects(node)
    old = find(e, "justify")
    if old is not None:
        e.remove(old)
    if how:
        e.insert(2, ["justify", *how])


def is_hidden(node: Node) -> bool:
    for n in (node, find(node, "effects") or []):
        if any(not isinstance(c, (list, QStr)) and c == "hide" for c in n):
            return True
        h = find(n, "hide")
        if h is not None:
            return len(h) < 2 or str(h[1]) != "no"
    return False


def set_hidden(node: Node, on: bool) -> None:
    if is_hidden(node) == on:
        return
    for n in (node, _effects(node)):
        n[:] = [c for c in n if head(c) != "hide"
                and (isinstance(c, (list, QStr)) or c != "hide")]
    if on:
        _effects(node).append(["hide", "yes"])


def set_width(shape: Node, width: float) -> bool:
    """Set the line width of a drawing; False if it had that width."""
    stroke = find(shape, "stroke")
    old = find(stroke if stroke is not None else shape, "width")
    if old is None:
        (stroke if stroke is not None else shape).append(["width", fmt(width)])
        return True
    if len(old) > 1 and abs(float(old[1]) - width) < 1e-6:
        return False
    old[:] = ["width", fmt(width)]
    return True


def new_format(fp: Node) -> bool:
    return any(find(n, "stroke") is not None for n in fp if isinstance(n, list)
               and head(n) in geo.FP_SHAPES) or any(
        str(p[1]) == "Reference" for p in find_all(fp, "property"))


def line_style(fp: Node, width: float) -> List[Node]:
    if new_format(fp):
        return [["stroke", ["width", fmt(width)], ["type", "solid"]]]
    return [["width", fmt(width)]]


def add_shape(fp: Node, shape: Node) -> None:
    """Insert a drawing before the pads and the 3D models."""
    place = next((i for i, n in enumerate(fp) if head(n) in ("pad", "model", "embedded_fonts")),
                 len(fp))
    fp.insert(place, shape)


def footprint_text(fp: Node, kind: str) -> Optional[Node]:
    for t in find_all(fp, "property"):
        if str(t[1]).lower() == kind:
            return t
    return next((t for t in find_all(fp, "fp_text") if str(t[1]) == kind), None)


def write_text(node: Node, value: str, x: float, y: float, angle: float, layer: str,
                size: float, thickness: float) -> None:
    node[2] = QStr(value)
    set_at(node, x, y, angle)
    old = find(node, "layer")
    if old is None:
        node.insert(4, ["layer", QStr(layer)])
    else:
        old[:] = ["layer", QStr(layer)]
    set_font(node, size, round(thickness, 3))
    justify(node)
    set_hidden(node, False)
