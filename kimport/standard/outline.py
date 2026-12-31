"""Outline of the case of a component, found in the drawings of a layer, and how far things are
from each other. Reads only: ``silkscreen.py`` draws.

An outline is a closed line, a list of points where a curve is cut in short segments. A round
case is a :class:`Circle`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple, Union

from kimport.kicad import geometry as geo
from kimport.kicad.geometry import Box, Point
from kimport.kicad.sexpr import Node, find, head

Segment = Tuple[Point, Point]

JOINED = 0.03               # ends of lines this close are the same corner
STEP = 15                   # degrees between two points of a curve
SQUARE = 0.93               # an outline that fills this share of its box is a rectangle


@dataclass(frozen=True)
class Circle:
    center: Point
    radius: float

    @property
    def box(self) -> Box:
        return Box(*self.center, *self.center).grown(self.radius)

    @property
    def area(self) -> float:
        return math.pi * self.radius ** 2

    def points(self, step: float = 3) -> List[Point]:
        count = round(360 / step)
        return [(self.center[0] + self.radius * math.cos(2 * math.pi * i / count),
                 self.center[1] + self.radius * math.sin(2 * math.pi * i / count))
                for i in range(count)]


Outline = Union[Circle, List[Point]]


# ------------------------------------------------------------ distances
def to_segment(p: Point, s: Segment) -> float:
    (x1, y1), (x2, y2) = s
    dx, dy = x2 - x1, y2 - y1
    long = dx * dx + dy * dy
    t = 0.0 if not long else min(1.0, max(0.0, ((p[0] - x1) * dx + (p[1] - y1) * dy) / long))
    return math.hypot(p[0] - x1 - t * dx, p[1] - y1 - t * dy)


def to_box(p: Point, box: Box) -> float:
    return math.hypot(max(box.x1 - p[0], 0.0, p[0] - box.x2),
                      max(box.y1 - p[1], 0.0, p[1] - box.y2))


def between(a: Box, b: Box) -> float:
    return math.hypot(max(a.x1 - b.x2, 0.0, b.x1 - a.x2), max(a.y1 - b.y2, 0.0, b.y1 - a.y2))


def area(points: Sequence[Point]) -> float:
    """Positive when the points turn clockwise on the screen (y pointing down)."""
    return sum(a[0] * b[1] - b[0] * a[1]
               for a, b in zip(points, [*points[1:], *points[:1]])) / 2


def inside(p: Point, points: Sequence[Point]) -> bool:
    odd = False
    for (x1, y1), (x2, y2) in zip(points, [*points[1:], *points[:1]]):
        if (y1 > p[1]) != (y2 > p[1]) and p[0] < (x2 - x1) * (p[1] - y1) / (y2 - y1) + x1:
            odd = not odd
    return odd


def depth(p: Point, outline: "Outline") -> float:
    """How far a point is inside an outline; less than 0 outside."""
    if isinstance(outline, Circle):
        return outline.radius - math.dist(p, outline.center)
    away = min(to_segment(p, s) for s in zip(outline, [*outline[1:], *outline[:1]]))
    return away if inside(p, outline) else -away


# ------------------------------------------------------------ reading drawings
def lines_of(shape: Node) -> List[Segment]:
    """A drawing as segments."""
    kind = head(shape)
    if kind == "fp_arc":
        ends = [geo.numbers(find(shape, k)) for k in ("start", "mid", "end")]
        if any(len(e) < 2 for e in ends):
            return []                          # the old format: kicad-cli converts it before
        points, closed = geo.arc_points(*((e[0], e[1]) for e in ends), STEP), False
    elif kind == "fp_circle":
        round_one = circle_of(shape)
        points, closed = (round_one.points(STEP) if round_one else []), True
    elif kind == "fp_rect":
        box = Box.around(geo.points_of(shape))
        points, closed = (box.corners if box else []), True
    else:
        points, closed = geo.points_of(shape), kind == "fp_poly"
    return list(zip(points, [*points[1:], *points[:1]] if closed else points[1:]))


def circle_of(shape: Node) -> Optional[Circle]:
    box = Box.around(geo.points_of(shape))
    return Circle(box.center, box.width / 2) if box is not None and box.width else None


def _loops(segments: Sequence[Segment]) -> List[List[Point]]:
    """The line around each group of segments that touch each other."""
    spots: Dict[Tuple[int, int], List[int]] = {}
    nodes: List[Point] = []

    def node(p: Point) -> int:
        cell = round(p[0] / JOINED), round(p[1] / JOINED)
        for cx in range(cell[0] - 1, cell[0] + 2):
            for cy in range(cell[1] - 1, cell[1] + 2):
                for i in spots.get((cx, cy), ()):
                    if math.dist(nodes[i], p) <= JOINED:
                        return i
        nodes.append(p)
        spots.setdefault(cell, []).append(len(nodes) - 1)
        return len(nodes) - 1

    links: Dict[int, set] = {}
    for a, b in segments:
        i, j = node(a), node(b)
        if i != j:
            links.setdefault(i, set()).add(j)
            links.setdefault(j, set()).add(i)
    loose = [i for i, near in links.items() if len(near) == 1]
    while loose:                               # lines that lead nowhere
        i = loose.pop()
        for j in links.pop(i, ()):
            links[j].discard(i)
            if len(links[j]) == 1:
                loose.append(j)
    links = {i: near for i, near in links.items() if near}
    loops = []
    while links:
        group, todo = set(), [next(iter(links))]
        while todo:
            i = todo.pop()
            if i not in group:
                group.add(i)
                todo += links[i]
        # From the leftmost corner, always take the first line on the same side.
        start = here = min(group, key=lambda i: nodes[i])
        back, loop = -math.pi / 2, [start]     # as if it came from above
        for _ in range(2 * len(group) + 2):
            x, y = nodes[here]
            before = loop[-2] if len(loop) > 1 else None
            ways = [(((math.atan2(nodes[j][1] - y, nodes[j][0] - x) - back) % (2 * math.pi))
                     or 2 * math.pi, j) for j in links[here] if j != before]
            if not ways:
                break
            there = min(ways)[1]
            if there == start:
                break
            back = math.atan2(y - nodes[there][1], x - nodes[there][0])
            loop.append(there)
            here = there
        if len(loop) > 2:
            loops.append([nodes[i] for i in loop])
        links = {i: near for i, near in links.items() if i not in group}
    return loops


def _simple(points: List[Point]) -> List[Point]:
    """Without the points in the middle of a straight line."""
    out = list(points)
    i = 0
    while i < len(out) and len(out) > 3:
        a, b, c = out[i - 1], out[i], out[(i + 1) % len(out)]
        if to_segment(b, (a, c)) < 0.01:
            del out[i]
            i = max(0, i - 1)
        else:
            i += 1
    return out


def case_outline(fp: Node, layer: str = "F.Fab") -> Optional[Outline]:
    """The largest closed line of a layer. The leads are smaller, a chamfer is ignored."""
    drawings = geo.shapes(fp, layer)
    found: List[Tuple[float, Outline]] = []
    for shape in drawings:
        if head(shape) == "fp_circle":
            circle = circle_of(shape)
            if circle is not None:
                found.append((circle.area, circle))
    segments = [s for n in drawings if head(n) != "fp_circle" for s in lines_of(n)]
    for loop in _loops(segments):
        loop = _simple(loop)
        found.append((abs(area(loop)), loop if area(loop) > 0 else loop[::-1]))
    if not found:
        return None
    size, best = max(found, key=lambda f: f[0])
    if isinstance(best, Circle):
        return best
    box = Box.around(best)
    if not box.width or not box.height:
        return None
    if size > SQUARE * box.width * box.height:
        return box.corners
    middle = box.center                        # a circle drawn with arcs
    radii = [math.dist(p, middle) for p in best]
    if len(best) > 8 and max(radii) - min(radii) < 0.03 * max(radii):
        return Circle(middle, max(radii))
    return best


def grown(outline: Outline, margin: float) -> Outline:
    """The outline, ``margin`` further from the case."""
    if isinstance(outline, Circle):
        return Circle(outline.center, outline.radius + margin)
    out = []
    for a, b, c in zip([*outline[-1:], *outline[:-1]], outline, [*outline[1:], *outline[:1]]):
        n1, n2 = _outward(a, b), _outward(b, c)
        turn = 1 + n1[0] * n2[0] + n1[1] * n2[1]
        scale = margin / max(turn, 0.3)        # a very sharp corner is not followed to its end
        out.append((b[0] + (n1[0] + n2[0]) * scale, b[1] + (n1[1] + n2[1]) * scale))
    return out


def _outward(a: Point, b: Point) -> Point:
    long = math.dist(a, b) or 1.0
    return (b[1] - a[1]) / long, (a[0] - b[0]) / long
