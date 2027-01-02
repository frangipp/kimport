"""Reads the units and the pins of a symbol."""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Tuple

from kimport.kicad import geometry as geo
from kimport.kicad import items as ki
from kimport.kicad.geometry import Box
from kimport.kicad.sexpr import Node, find, find_all


def pin_text(pin: Node, what: str) -> str:
    n = find(pin, what)
    return str(n[1]) if n and len(n) > 1 else ""


def units_of(sym: Node) -> List[Tuple[str, Node]]:
    """The symbol itself and its units (``_1_1``), which hold pins and drawings."""
    name = ki.symbol_name(sym)
    return [("", sym)] + [(str(u[1])[len(name):], u) for u in find_all(sym, "symbol")]


def pins_of(sym: Node) -> List[Tuple[str, Node]]:
    return [(suffix, p) for suffix, u in units_of(sym) for p in find_all(u, "pin")]


def pin_direction(angle: float) -> Tuple[int, int]:
    """From the connection point to the body."""
    return {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}.get(round(angle) % 360, (1, 0))


def pin_ends(pin: Node) -> Optional[Tuple[Tuple[float, float], Tuple[float, float], float]]:
    """Connection point, end on the body, angle."""
    at, length = geo.numbers(find(pin, "at")), geo.numbers(find(pin, "length"))
    if len(at) < 2:
        return None
    angle = at[2] if len(at) > 2 else 0.0
    size = length[0] if length else 0.0
    dx, dy = pin_direction(angle)
    return (at[0], at[1]), (at[0] + dx * size, at[1] + dy * size), angle


def pin_lines(pins: Iterable[Node]) -> List[Box]:
    return [Box.around(e[:2]).grown(0.7) for e in map(pin_ends, pins) if e]


def over_a_pin(lines: List[Box], shape: Node) -> bool:
    """Small drawing lying on one of these pins, outside the body."""
    box = geo.shapes_box([shape])
    if box is None or max(box.width, box.height) > 2.0:
        return False
    return any(line.x1 <= box.x1 and box.x2 <= line.x2 and line.y1 <= box.y1
               and box.y2 <= line.y2 for line in lines)


def base_name(pin: Node) -> str:
    """Name without the number some providers add, VSS_1, VSS_2, nor the count of pads that
    ``stacking`` adds, VSS[2]."""
    name, count = pin_text(pin, "name"), len(pad_numbers(pin))
    if count > 1 and name.endswith(f"[{count}]"):
        return name[:name.rindex("[")] or name
    return re.sub(r"_\d+$", "", name) or name


def pad_numbers(pin: Node) -> List[str]:
    """The pads of a pin: several if it is stacked already, ``[1,3-5]``."""
    text = pin_text(pin, "number")
    if not (text.startswith("[") and text.endswith("]")):
        return [text] if text else []
    out: List[str] = []
    for part in text[1:-1].split(","):
        ends = re.fullmatch(r"\s*([A-Za-z]*)(\d+)\s*-\s*([A-Za-z]*)(\d+)\s*", part)
        if ends and ends.group(1) == ends.group(3) and int(ends.group(2)) <= int(ends.group(4)):
            out += [f"{ends.group(1)}{n}" for n in range(int(ends.group(2)),
                                                         int(ends.group(4)) + 1)]
        elif part.strip():
            out.append(part.strip())
    return out


def natural(text: str) -> List:
    """Sort key of a pad number: A2 before A10."""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|\D+", text)]
