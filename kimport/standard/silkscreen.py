"""The silkscreen rule of footprints: one line around the case, taken from the fabrication
layer, and a mark that shows pin 1.

The line keeps away from the pads. The mark is outside the case, to be seen once the part is
soldered, and inside the courtyard, so the footprint does not take more room. When there is no
place for a triangle or a dot, the line itself shows pin 1: it is not the same on that side.

A wrong mark is worse than none. For a part with two pads, the mark must be on the right one: the
cathode of a diode, the positive side of a capacitor. When the names of the pins or the drawings
of the archive do not agree with pin 1, the fix waits for the user.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence, Tuple

from kimport.kicad import geometry as geo
from kimport.kicad import items as ki
from kimport.kicad.geometry import Box, fmt
from kimport.kicad.sexpr import Node, QStr, dumps, find, find_all
from kimport.standard.drawing import add_shape, line_style, new_format
from kimport.standard.fixes import Context, noted, original_symbols, unsure
from kimport.standard.outline import (Circle, Outline, Point, Segment, between, case_outline, depth, grown,
                                      inside, lines_of, to_box, to_segment)
from kimport.standard.pins import pad_numbers, pin_text, pins_of
from kimport.standard.rules import DOT, NO_MARK, TRIANGLE

LAYER = "F.SilkS"
BESIDE = 0.05               # between the case and the line, so that it is seen
SHORTEST = 0.2              # shorter pieces of line are left out
DASH = 1.3                  # so are the pieces between two pads, up to this long
OUTSIDE = 1.0               # how far out of the courtyard the mark may go, as a last resort
STUB = 0.5                  # shorter ends of the line may give way to a longer line
REACH = 2.0                 # the mark is at most this far from its pad
BETWEEN = 1.0               # a place this much farther is better than one between two pads
CLEARLY = 1.6               # there, the other pads are at least this many times farther
CELL = 0.5
GRID = 0.05                 # step of the places tried for the mark
FIRST = ("1", "A1", "K", "+")                   # names of the first pad
MINUS = ("K", "C", "CATHODE", "CATH", "KATHODE", "-", "NEG", "NEGATIVE", "MINUS", "N")
PLUS = ("A", "ANODE", "+", "POS", "POSITIVE", "PLUS", "P")
DIODES = ("D", "LED", "Z", "ZD", "TVS")         # reference prefixes: marked on the cathode
POLAR = (*DIODES, "BT", "BAT")
NEVER = ("R", "RV", "RT", "TH", "F", "FB", "Y", "X", "SW", "S", "JP", "TP")   # no direction
POLAR_CAPACITOR = re.compile(r"capp|capae|capmp|capa|\bcp_|elec|tant|polar", re.I)
MANY = 4                    # with more dashes than this, there is no line around the case
HOW = {TRIANGLE: "a triangle", DOT: "a dot"}


@dataclass(frozen=True)
class _Pad:
    """A pad, or a hole, that the silkscreen must not cover."""
    number: str
    box: Box
    round: bool

    def distance(self, p: Point) -> float:
        if self.round:
            return max(0.0, math.dist(p, self.box.center) - self.box.width / 2)
        return to_box(p, self.box)


@dataclass(frozen=True)
class _Target:
    """Where the mark must go."""
    pad: Optional[_Pad] = None               # None: the part has no direction
    note: str = ""                           # why it is not sure


Piece = List[Point]                          # points joined by lines


# ------------------------------------------------------------ pads
def _pads(fp: Node) -> List[_Pad]:
    out = []
    for node in find_all(fp, "pad"):
        layers = [str(x) for x in (find(node, "layers") or [])[1:]]
        for pad in geo.pads(["footprint", node]):
            if pad.kind != "np_thru_hole" and layers and not any(
                    x in ("F.Cu", "*.Cu", "F&B.Cu", "F.Mask", "*.Mask") for x in layers):
                continue                       # solder paste only, or under the board
            box = pad.box
            if pad.shape == "custom":
                box = geo.union(box, _drawn(node)) or box
            out.append(_Pad(pad.number, box, pad.shape == "circle"))
    return out


def _drawn(pad: Node) -> Optional[Box]:
    """What the drawings of a pad of a special shape cover."""
    at = geo.numbers(find(pad, "at"))
    turn = math.radians(at[2]) if len(at) > 2 else 0.0
    c, s = math.cos(turn), math.sin(turn)
    points = [p for n in (find(pad, "primitives") or [])[1:] if isinstance(n, list)
              for p in geo.points_of(["fp_" + str(n[0])[3:], *n[1:]])]
    return Box.around((at[0] + x * c + y * s, at[1] - x * s + y * c) for x, y in points)


# ------------------------------------------------------------ the line around the case
def _free(segment: Segment, pads: Sequence[_Pad], clear: float) -> List[Segment]:
    """The parts of a line that are far enough from the pads."""
    (x1, y1), (x2, y2) = segment
    long = math.dist(*segment)
    if long < 1e-6:
        return []

    def at(t: float) -> Point:
        return x1 + (x2 - x1) * t, y1 + (y2 - y1) * t

    around, taken = Box.around(segment), []
    for pad in pads:
        if between(around, pad.box) >= clear:
            continue
        low, high = 0.0, 1.0                   # the distance to a pad has one lowest point
        while high - low > 1e-5:
            a, b = low + (high - low) / 3, high - (high - low) / 3
            if pad.distance(at(a)) <= pad.distance(at(b)):
                high = b
            else:
                low = a
        near = (low + high) / 2
        if pad.distance(at(near)) >= clear - 1e-6:
            continue
        ends = []
        for end in (0.0, 1.0):
            close, far = near, end
            if pad.distance(at(end)) >= clear:
                while abs(far - close) > 1e-5:
                    middle = (close + far) / 2
                    if pad.distance(at(middle)) < clear:
                        close = middle
                    else:
                        far = middle
            ends.append(far)
        taken.append(tuple(ends))
    out, start = [], 0.0
    for a, b in [*sorted(taken), (1.0, 1.0)]:
        if a > start and (a - start) * long > 1e-3:
            out.append((at(start), at(a)))
        start = max(start, b)
    return out


def _pieces(outline: Outline, pads: Sequence[_Pad], clear: float) -> List[Piece]:
    points = outline.points() if isinstance(outline, Circle) else outline
    pieces: List[Piece] = []
    for segment in zip(points, [*points[1:], *points[:1]]):
        for a, b in _free(segment, pads, clear):
            if pieces and math.dist(pieces[-1][-1], a) < 1e-6:
                pieces[-1].append(b)
            else:
                pieces.append([a, b])
    if len(pieces) > 1 and math.dist(pieces[-1][-1], pieces[0][0]) < 1e-6:
        pieces[0] = pieces.pop() + pieces[0][1:]
    pieces = [p for p in pieces if _long(p) >= SHORTEST]
    # A dash between two pads of a row says nothing, unless there is nothing else.
    lines = [p for p in pieces if len(p) > 2 or _long(p) > DASH]
    return lines or (pieces if len(pieces) <= MANY else [])


def _long(piece: Piece) -> float:
    return sum(math.dist(a, b) for a, b in zip(piece, piece[1:]))


def _segments(pieces: Sequence[Piece]) -> List[Segment]:
    return [s for p in pieces for s in zip(p, p[1:])]


# ------------------------------------------------------------ which pad has the mark
def _target(fp: Node, ctx: Context, pads: Sequence[_Pad]) -> _Target:
    pads = [p for p in pads if p.number]
    numbers = {p.number for p in pads}
    if len(numbers) < 2:
        return _Target()
    every = Box.around(c for p in pads for c in p.box.corners)
    first = next((sorted((p for p in pads if p.number == n), key=lambda p: -math.dist(
        p.box.center, every.center))[0] for n in FIRST if n in numbers), None)
    drawn = _old_mark(fp, pads)
    if len(numbers) == 2 and (first is None or not ctx.connector):
        return _two_pads(fp, ctx, pads, first, drawn)
    if first is None:
        return _Target(None, "no pad is called 1 or A1: the footprint has no mark")
    if drawn is not None and drawn.number != first.number and math.dist(
            drawn.box.center, first.box.center) > max(every.width, every.height) / 2:
        return _Target(first, f"the footprint had a mark near pad {drawn.number}: check where "
                              f"pin 1 is")
    return _Target(first)


def _two_pads(fp: Node, ctx: Context, pads: Sequence[_Pad], first: Optional[_Pad],
              drawn: Optional[_Pad]) -> _Target:
    """A part with two pads needs a mark only if it has a direction."""
    names, prefixes = {}, set()
    for symbol in original_symbols(ctx.plan, ki.footprint_name(fp)):
        prefixes.add((ki.get_property(symbol, "Reference") or "").rstrip("?*").upper())
        for _, pin in pins_of(symbol):
            for number in pad_numbers(pin):
                names[number] = pin_text(pin, "name").strip(" ~").upper()
    for pad in pads:
        names[pad.number] = names.get(pad.number) or pad.number.upper()
    diode = bool(prefixes & set(DIODES)) or not prefixes and any(
        n in ("K", "CATHODE") for n in names.values())
    words, others = (MINUS, PLUS) if diode else (PLUS, MINUS)
    what = "the cathode" if diode else "the + side"
    known = any(names[p.number] in words + others for p in pads)
    marked = next((p for p in pads if names[p.number] in words), None) or next(
        (p for p in pads if known and names[p.number] not in others), None)
    if marked is not None:
        if first is not None and marked.number != first.number:
            return _Target(marked, f"{what} is pad {marked.number}, not pad {first.number}: check "
                                   f"it in the datasheet")
        if drawn is not None and drawn.number != marked.number:
            return _Target(marked, f"{what} is pad {marked.number}, but the footprint had its "
                                   f"mark near pad {drawn.number}: check it in the datasheet")
        return _Target(marked)
    polar = bool(prefixes & set(POLAR)) or "C" in prefixes and bool(
        POLAR_CAPACITOR.search(ki.footprint_name(fp)))
    if not polar and (drawn is None or prefixes & set(NEVER)):
        return _Target()                       # some providers draw a dot on every part
    if first is None or drawn is None or drawn.number != first.number:
        return _Target(drawn or first, "the direction of the part is not sure: check it in the "
                                       "datasheet")
    return _Target(first)


def _old_mark(fp: Node, pads: Sequence[_Pad]) -> Optional[_Pad]:
    """The pad that the drawings of the archive show, if they do."""
    shapes = geo.shapes(fp, LAYER)
    if len({p.number for p in pads}) == 2:     # more ink on one side of the case
        a = pads[0]
        b = next(p for p in pads if p.number != a.number)
        case = geo.body_box(fp)
        if case is not None and abs(math.dist(case.center, a.box.center) - math.dist(
                case.center, b.box.center)) > 0.05 * case.longest:
            return None                        # the case itself is not in the middle
        ink = [0.0, 0.0]
        for shape in shapes:
            for p, q in lines_of(shape):
                n = max(1, round(math.dist(p, q) / 0.05))
                for i in range(n):
                    x, y = (p[0] + (q[0] - p[0]) * (i + .5) / n, p[1] + (q[1] - p[1]) * (i + .5) / n)
                    side = math.dist((x, y), a.box.center) - math.dist((x, y), b.box.center)
                    if abs(side) > 0.02 and (case is None or to_box((x, y), case) > 0.2):
                        ink[side > 0] += math.dist(p, q) / n
        if abs(ink[0] - ink[1]) < 0.05 * sum(ink) + 0.1:
            return None
        return a if ink[0] > ink[1] else b
    small = [b for b in (geo.shapes_box([s]) for s in shapes)
             if b is not None and b.longest <= geo.MARK]
    lines = [b for b in (geo.shapes_box([s]) for s in shapes) if b is not None]
    alone = [b for b in small if sum(b.touches(o, geo.TOUCH) for o in lines) == 1
             and b.width > 0.01 and b.height > 0.01]
    if len(alone) != 1:
        return None
    pad = min(pads, key=lambda p: to_box(alone[0].center, p.box))
    # Some providers count the pads: a small line every ten pads.
    return None if pad.number.isdigit() and int(pad.number) % 10 == 0 else pad


# ------------------------------------------------------------ the mark
@dataclass(frozen=True)
class _Room:
    """What the mark must keep away from, and where it must stay."""
    limits: Box                                # the courtyard
    case: Outline
    pads: Sequence[_Pad]
    lines: Sequence[Segment]                   # around the case, unless it is round
    line: float                                # half the width of the lines
    center: Point                              # of the footprint


def _place(kind: str, size: float, line: float, pad: _Pad, room: _Room, clear: float
           ) -> Optional[List[Point]]:
    """Corners of the triangle, or the centre of the dot, at the best place near a pad.

    ``line``: half the width of the line of the triangle.
    """
    half = line if kind == TRIANGLE else 0.0
    area = Box(max(room.limits.x1 + half, pad.box.x1 - REACH),
               max(room.limits.y1 + half, pad.box.y1 - REACH),
               min(room.limits.x2 - half, pad.box.x2 + REACH),
               min(room.limits.y2 - half, pad.box.y2 + REACH))
    clear += half
    near = [p for p in room.pads if between(p.box, area) < clear]
    lines = [s for s in room.lines if between(Box.around(s), area) < 1]
    blocked: Dict[Tuple[int, int], bool] = {}  # cells where nothing can be: most of them

    def is_blocked(x: float, y: float) -> bool:
        cell = int(x // CELL), int(y // CELL)
        if cell not in blocked:
            middle = (cell[0] + 0.5) * CELL, (cell[1] + 0.5) * CELL
            box = Box(*middle, *middle).grown(CELL / 2)
            blocked[cell] = any(
                all(p.distance(c) < clear for c in box.corners) for p in near) or (
                depth(middle, room.case) > CELL)
        return blocked[cell]

    places = []
    for i in range(int((area.width - size) / GRID + 1e-6) + 1):
        for j in range(int((area.height - size) / GRID + 1e-6) + 1):
            at = area.x1 + size / 2 + i * GRID, area.y1 + size / 2 + j * GRID
            if not is_blocked(*at):
                before = _is_before(at, pad, room.center)
                places.append((_score(at, pad) + BETWEEN * (not before), at, before))
    for _, at, before in sorted(places):
        if not _shows(at, pad, near, 1 if before else CLEARLY):
            continue
        for way in _ways(at, room.center) if kind == TRIANGLE else ((0, 0),):
            points = [(at[0] + x, at[1] + y) for x, y in _shape(size, way)]
            if _fits(points, near, lines, room, clear, half):
                return points if kind == TRIANGLE else [at]
    return None


def _is_before(at: Point, pad: _Pad, center: Point) -> bool:
    """Seen from the centre, the mark is behind the pad: not between two pads."""
    return math.dist(at, center) >= math.dist(pad.box.center, center) - 1e-6


def _ways(at: Point, center: Point) -> List[Tuple[int, int]]:
    """Where the right angle of the triangle can point to, for the centre to be ahead of it.

    Its two equal sides are parallel to the sides of the pads.
    """
    x, y = center[0] - at[0], center[1] - at[1]
    return [(dx, dy) for dx in (1, -1) for dy in (1, -1)
            if dx * x + dy * y >= max(abs(x), abs(y)) - 1e-6]


def _shape(size: float, way: Tuple[int, int]) -> List[Point]:
    """A triangle with its right angle on the side of ``way``, or the points around a dot."""
    if way == (0, 0):
        return Circle((0.0, 0.0), size / 2).points(30)
    x, y = way[0] * size / 2, way[1] * size / 2
    return [(x, y), (-x, y), (x, -y)]


def _score(at: Point, pad: _Pad) -> float:
    """Low when the mark is close to the pad, and in line with it."""
    x, y = pad.box.center
    return round(to_box(at, pad.box) + 0.5 * min(abs(at[1] - y), abs(at[0] - x)), 4)


def _fits(points: Sequence[Point], pads: Sequence[_Pad], lines: Sequence[Segment], room: _Room,
          clear: float, half: float) -> bool:
    middle = (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
    corners = [*points, middle]
    sides = list(zip(points, [*points[1:], *points[:1]]))
    corners += [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in sides]
    if any(pad.distance(p) < clear - 1e-6 for pad in pads for p in corners):
        return False
    box = Box.around(points)
    if any(any(to_segment(c, s) < clear for s in sides) for pad in pads
           if between(pad.box, box) < clear for c in pad.box.corners):
        return False
    gap = room.line + half + BESIDE
    if isinstance(room.case, Circle):          # the line is around the whole case
        return all(depth(p, room.case) < -gap - room.line - BESIDE for p in corners)
    if any(inside(p, room.case) for p in corners) or any(
            any(to_segment(c, s) < half + BESIDE for s in sides) for c in room.case):
        return False
    return not any(to_segment(p, s) < gap for s in lines for p in corners) and not any(
        to_segment(end, s) < gap for line in lines for end in line for s in sides)


def _shows(at: Point, pad: _Pad, pads: Sequence[_Pad], times: float) -> bool:
    """The mark can only be read as the one of this pad."""
    mine = to_box(at, pad.box)
    return all(times * mine + 0.1 < to_box(at, p.box) for p in pads if p.number != pad.number)


# ------------------------------------------------------------ a line that shows pin 1
def _uneven(pieces: List[Piece], outline: Outline, pad: _Pad, room: _Room, clear: float
            ) -> Optional[Tuple[List[Piece], str]]:
    """Make the line different near a pad: longer, or else open."""
    longer = _longer(pieces, pad, room, clear)
    if longer is not None:
        return longer, "a longer line"
    points = outline.points() if isinstance(outline, Circle) else outline
    spot = min(points, key=lambda p: to_box(p, pad.box))
    if not isinstance(outline, Circle):        # the closest point, when it is far from a corner
        sides = zip(points, [*points[1:], *points[:1]])
        side = min(sides, key=lambda s: to_segment(pad.box.center, s))
        if to_segment(pad.box.center, side) + 1.5 < math.dist(spot, pad.box.center):
            spot = _nearest(pad.box.center, side)
    box = Box.around(points)
    for part in (0.25, 0.35):
        cut = min(max(0.6, part * min(box.width, box.height)), 2.5)
        hole = _Pad("", Box(*spot, *spot), True)
        left = [q for p in pieces for q in _cut(p, hole, cut)]
        left = [p for p in left if _long(p) >= SHORTEST]
        gone = [p for p in _sample(pieces) if math.dist(p, spot) < cut]
        if left and len(gone) > 3 and _only_there(gone, _segments(left), box):
            return left, "an open line"
    return None


def _nearest(p: Point, s: Segment) -> Point:
    (x1, y1), (x2, y2) = s
    dx, dy = x2 - x1, y2 - y1
    t = min(1.0, max(0.0, ((p[0] - x1) * dx + (p[1] - y1) * dy) / (dx * dx + dy * dy or 1)))
    return x1 + t * dx, y1 + t * dy


def _cut(piece: Piece, hole: _Pad, radius: float) -> List[Piece]:
    out: List[Piece] = []
    for s in zip(piece, piece[1:]):
        for a, b in _free(s, [hole], radius):
            if out and math.dist(out[-1][-1], a) < 1e-6:
                out[-1].append(b)
            else:
                out.append([a, b])
    if len(out) > 1 and math.dist(piece[0], piece[-1]) < 1e-6 and math.dist(
            out[-1][-1], out[0][0]) < 1e-6:
        out[0] = out.pop() + out[0][1:]
    return out


def _sample(pieces: Sequence[Piece]) -> List[Point]:
    out = []
    for (x1, y1), (x2, y2) in _segments(pieces):
        n = max(1, round(math.dist((x1, y1), (x2, y2)) / 0.05))
        out += [(x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n) for i in range(n + 1)]
    return out


def _only_there(points: Sequence[Point], lines: Sequence[Segment], box: Box) -> bool:
    """Another side of the part has a line at the same place."""
    cx, cy = (2 * v for v in box.center)
    for turn in (lambda p: (cx - p[0], p[1]), lambda p: (p[0], cy - p[1]),
                 lambda p: (cx - p[0], cy - p[1])):
        same = sum(any(to_segment(turn(p), s) < 0.1 for s in lines) for p in points)
        if same > 0.6 * len(points):
            return True
    return False


def _longer(pieces: List[Piece], pad: _Pad, room: _Room, clear: float) -> Optional[List[Piece]]:
    """Lines that go on to the end of the pad, beside it."""
    ends = []
    for i, piece in enumerate(pieces):
        if math.dist(piece[0], piece[-1]) < 1e-6:
            continue
        for back in (False, True):
            line = piece[::-1] if back else piece
            if len(line) > 2 and math.dist(*line[-2:]) < STUB:
                line = line[:-1]               # not the short end that turns the corner
            (x1, y1), (x2, y2) = line[-2:]
            if abs(x1 - x2) > 1e-6 and abs(y1 - y2) > 1e-6:
                continue
            ends.append((to_box((x2, y2), pad.box), i, back, len(piece) - len(line)))
    if not ends:
        return None
    closest = min(ends)[0]
    out, done = [list(p) for p in pieces], False
    for gap, i, back, short in ends:
        if gap > closest + 0.1 or gap > 1:
            continue
        line = out[i][::-1] if back else out[i]
        line = line[:len(line) - short]
        (x1, y1), (x2, y2) = line[-2:]
        long = math.dist((x1, y1), (x2, y2))
        ux, uy = (x2 - x1) / long, (y2 - y1) / long
        inner = room.limits.grown(-room.line)
        far = (max(0, inner.x2 - x2) if ux > 0 else max(0, x2 - inner.x1)) if ux else (
            max(0, inner.y2 - y2) if uy > 0 else max(0, y2 - inner.y1))
        want = max((c[0] - x2) * ux + (c[1] - y2) * uy for c in pad.box.corners)
        reach = min(far, want)
        if reach < 0.3:
            continue
        end = (x2 + ux * reach, y2 + uy * reach)
        free = _free(((x2, y2), end), room.pads, clear)
        if len(free) != 1 or math.dist(free[0][0], (x2, y2)) > 1e-3 or math.dist(*free[0]) < 0.3:
            continue
        new = line[:-1] + [free[0][1]]
        out[i], done = (new[::-1] if back else new), True
    return out if done else None


# ------------------------------------------------------------ the rule
def _box(outline: Outline) -> Box:
    return outline.box if isinstance(outline, Circle) else Box.around(outline)


class _Design:
    """The silkscreen of a footprint, with its mark near ``pad``."""

    def __init__(self, fp: Node, ctx: Context, case: Outline, pads: Sequence[_Pad],
                 pad: Optional[_Pad]):
        self.how, self.outside = "", False
        kind, size = str(ctx.options["silk_mark"]), ctx.options["silk_mark_size"]
        thin = ctx.options["silk_mark_line"]
        width, clear = ctx.options["silk_line"], ctx.options["silk_clear"]
        line, mark = grown(case, BESIDE + width / 2), None
        # The convention recommends a distance to the pads, and allows the width of the line.
        distances = sorted({clear, min(clear, max(width, ctx.options["mask_margin"]))},
                           reverse=True)
        self.pieces = next((p for g in distances for p in [_pieces(line, pads, g + width / 2)]
                            if p), [])
        if pad is not None and kind != NO_MARK:
            limits = geo.shapes_box(geo.shapes(fp, "F.CrtYd")) or geo.union(
                _box(case), *(p.box for p in pads)).grown(ctx.options["courtyard_margin"])
            lines = [] if isinstance(case, Circle) else _segments(self.pieces)
            room = _Room(limits, case, pads, lines, width / 2,
                         geo.union(*(p.box for p in pads)).center)
            if kind in HOW:
                mark = next((m for g in distances for m in [
                    _place(kind, size, thin / 2, pad, room, g)]
                             if m), None)
                self.how = HOW[kind]
            if mark is None:
                self.pieces, self.how = next((u for g in distances for u in [
                    _uneven(self.pieces, line, pad, room, g + width / 2)] if u),
                    (self.pieces, ""))
            if not self.how:                   # better than no mark at all
                mark = _place(TRIANGLE, size, thin / 2, pad,
                              replace(room, limits=limits.grown(OUTSIDE)), distances[-1])
                self.how, self.outside = HOW[TRIANGLE] if mark else "", True
        self.shapes = _draw(fp, self.pieces, line, width)
        if mark is not None:
            self.shapes.append(_drawn_mark(fp, mark, size, thin))

    def same(self, shapes: Sequence[Node]) -> bool:
        return sorted(map(_key, shapes)) == sorted(map(_key, self.shapes))


def silkscreen(fp: Node, ctx: Context) -> Optional[str]:
    case = case_outline(fp)
    whole = geo.union(geo.pads_box(fp), geo.shapes_box(geo.shapes(fp, "F.Fab")))
    if case is None or _box(case).longest < 0.2 * whole.longest:
        return None                            # not the case, but a detail
    pads, old = _pads(fp), geo.shapes(fp, LAYER)
    target = _target(fp, ctx, pads)
    new = _Design(fp, ctx, case, pads, target.pad)
    if not new.shapes or new.same(old):        # no room: what there is stays
        return None
    if len({p.number for p in pads if p.number}) == 2 and any(
            _Design(fp, ctx, case, pads, p).same(old) for p in pads if p.number):
        return None                            # ours, and its symbol is not there to tell more
    gone = {id(n) for n in old}
    fp[:] = [n for n in fp if id(n) not in gone]
    for shape in new.shapes:
        add_shape(fp, shape)
    text = f"{'redrawn' if old else 'drawn'} around the case" if new.pieces else (
        "no line, for want of room between the pads")
    if target.pad is None or ctx.options["silk_mark"] == NO_MARK:
        return noted(text, target.note) if target.note else text
    if not new.how:
        return unsure(text + ", without a mark", f"no room to show pad {target.pad.number}")
    text += f", {new.how} shows pad {target.pad.number}"
    if target.note:
        return unsure(text, target.note)
    return noted(text, "no room inside the courtyard: the triangle is outside"
                 ) if new.outside else text


def _key(shape: Node) -> str:
    """The same for two drawings that look the same."""
    parts = [n for n in shape[1:] if isinstance(n, list) and str(n[0]) not in (
        "uuid", "tstamp", "layer")]
    return str(shape[0]) + dumps(["x", *parts])


def _xy(name: str, p: Point) -> Node:
    return [name, fmt(round(p[0], 3)), fmt(round(p[1], 3))]


def _draw(fp: Node, pieces: Sequence[Piece], outline: Outline, width: float) -> List[Node]:
    new, out = new_format(fp), []
    style, layer = line_style(fp, width), ["layer", QStr(LAYER)]
    for piece in pieces:
        if not (isinstance(outline, Circle) and new):   # an old file has other arcs
            out += [["fp_line", _xy("start", a), _xy("end", b), *style, layer]
                    for a, b in zip(piece, piece[1:])]
        elif math.dist(piece[0], piece[-1]) < 1e-6:
            out.append(["fp_circle", _xy("center", outline.center),
                        _xy("end", (outline.center[0] + outline.radius, outline.center[1])),
                        *style, ["fill", "no"], layer])
        else:
            half = _long(piece) / 2 / outline.radius
            x, y = outline.center
            first = math.atan2(piece[0][1] - y, piece[0][0] - x) + half
            middle = (x + outline.radius * math.cos(first), y + outline.radius * math.sin(first))
            out.append(["fp_arc", _xy("start", piece[0]), _xy("mid", middle), _xy("end", piece[-1]),
                        *style, layer])
    return out


def is_mark(shape: Node) -> bool:
    """A small triangle: it keeps the width of its line."""
    box = geo.shapes_box([shape])
    return str(shape[0]) == "fp_poly" and box is not None and box.longest <= geo.MARK and len(
        set(geo.points_of(shape))) == 3


def _drawn_mark(fp: Node, mark: Sequence[Point], size: float, line: float) -> Node:
    new, layer = new_format(fp), ["layer", QStr(LAYER)]
    if len(mark) > 1:
        return ["fp_poly", ["pts", *(_xy("xy", p) for p in mark)], *line_style(fp, line),
                ["fill", "no" if new else "none"], layer]
    (x, y), = mark
    return ["fp_circle", _xy("center", (x, y)), _xy("end", (x + size / 2, y)),
            *line_style(fp, 0), ["fill", "yes" if new else "solid"], layer]
