"""Positions and sizes of what a symbol or footprint tree contains. Reads only.

Footprint coordinates are those of the file: millimetres, y pointing down.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

from kimport.kicad.sexpr import Node, find, find_all, head

FP_SHAPES = ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_curve")


@dataclass(frozen=True)
class Box:
    x1: float
    y1: float
    x2: float
    y2: float

    @classmethod
    def around(cls, points: Iterable[Tuple[float, float]]) -> Optional["Box"]:
        pts = list(points)
        if not pts:
            return None
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return cls(min(xs), min(ys), max(xs), max(ys))

    @property
    def width(self) -> float:
        return self.x2 - self.x1

    @property
    def height(self) -> float:
        return self.y2 - self.y1

    @property
    def center(self) -> Tuple[float, float]:
        return (self.x1 + self.x2) / 2, (self.y1 + self.y2) / 2

    @property
    def corners(self) -> List[Tuple[float, float]]:
        return [(self.x1, self.y1), (self.x2, self.y1), (self.x2, self.y2), (self.x1, self.y2)]

    def grown(self, margin: float) -> "Box":
        return Box(self.x1 - margin, self.y1 - margin, self.x2 + margin, self.y2 + margin)

    def farthest_side(self, other: "Box") -> float:
        """Largest distance between the same sides of two boxes."""
        return max(abs(self.x1 - other.x1), abs(self.y1 - other.y1),
                   abs(self.x2 - other.x2), abs(self.y2 - other.y2))


def union(*boxes: Optional[Box]) -> Optional[Box]:
    return Box.around(c for b in boxes if b is not None for c in b.corners)


def fmt(value: float) -> str:
    """Number as KiCad writes it: no useless zero, no ``-0``."""
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def numbers(node: Optional[Node]) -> List[float]:
    """The numbers of a flat node: ``(at 1 2 90)`` gives ``[1, 2, 90]``."""
    out = []
    for x in (node or [])[1:]:
        if not isinstance(x, list):
            try:
                out.append(float(x))
            except ValueError:
                pass
    return out


def layer_of(node: Node) -> str:
    layer = find(node, "layer")
    return str(layer[1]) if layer and len(layer) > 1 else ""


def points_of(node: Node) -> List[Tuple[float, float]]:
    """Points that bound a drawing (line, rectangle, circle, arc, polygon), without its
    line width. An arc is bounded by its ends and its middle, or by its whole circle in
    the old format."""
    def xy(name):
        n = numbers(find(node, name))
        return (n[0], n[1]) if len(n) >= 2 else None

    kind = (head(node) or "").replace("fp_", "")
    pts = find(node, "pts")
    if pts is not None:
        return [(n[0], n[1]) for n in map(numbers, find_all(pts, "xy")) if len(n) >= 2]
    if kind == "circle" or (kind == "arc" and find(node, "angle") is not None):
        center = xy("center") or xy("start")
        radius = numbers(find(node, "radius"))
        edge = xy("end")
        if center is None or not (radius or edge):
            return []
        r = radius[0] if radius else math.dist(center, edge)
        return [(center[0] - r, center[1] - r), (center[0] + r, center[1] + r)]
    return [p for p in map(xy, ("start", "mid", "end")) if p]


def shapes(fp: Node, layer: str) -> List[Node]:
    """Drawings of a footprint on a layer (texts and pads excluded)."""
    return [n for n in fp if isinstance(n, list) and head(n) in FP_SHAPES
            and layer_of(n) == layer]


def shapes_box(nodes: Iterable[Node]) -> Optional[Box]:
    return Box.around(p for n in nodes for p in points_of(n))


@dataclass(frozen=True)
class Pad:
    number: str
    kind: str          # smd | thru_hole | np_thru_hole | connect
    shape: str
    box: Box
    hole: Optional[Box] = None


def pads(fp: Node) -> List[Pad]:
    out = []
    for p in find_all(fp, "pad"):
        at, size = numbers(find(p, "at")), numbers(find(p, "size"))
        if len(p) < 4 or len(at) < 2 or not size:
            continue
        drill = numbers(find(p, "drill"))
        out.append(Pad(str(p[1]), str(p[2]), str(p[3]), _turned(at, size),
                       _turned(at, drill) if drill else None))
    return out


def _turned(at: List[float], size: List[float]) -> Box:
    """Box around a rectangle turned by the angle of ``at``."""
    w, h = size[0], size[-1]
    a = math.radians(at[2]) if len(at) > 2 else 0.0
    half_w = (abs(w * math.cos(a)) + abs(h * math.sin(a))) / 2
    half_h = (abs(w * math.sin(a)) + abs(h * math.cos(a))) / 2
    return Box(at[0] - half_w, at[1] - half_h, at[0] + half_w, at[1] + half_h)


def pads_box(fp: Node) -> Optional[Box]:
    return union(*(p.box for p in pads(fp)))
