"""Finds how to put a 3D model on its footprint.

The places where the model touches the board must fall on the pads, and its pins must go
through the holes. Every way of laying the model on one of its faces is tried, and the one
that serves the most pads wins. The current placement is kept when it is as good.

The board is as high as it can be with everything below it inside a hole. Without holes, it
is at the lowest point of the model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from kimport.kicad.geometry import Box, Pad, union
from kimport.standard.step_model import IDENTITY, Matrix, Point, apply, multiply

Triple = Tuple[float, float, float]

CONTACT = 0.03          # height above the lowest point that still touches the board
REACH = 0.05            # a contact this far outside a pad still counts
GOOD = 0.9              # share of the pads to reach for a placement to be trusted
POOR = 0.6              # below this, nothing is proposed
FLOATING = 0.05         # height error that is worth correcting
SAME = 0.5              # two placements this close to the outline are as good
PIN = 0.3               # a pin goes at least this far below the board
VIA = 0.35              # a smaller hole is a via: no pin goes through it


@dataclass(frozen=True)
class Placement:
    """As KiCad stores it: millimetres, and degrees around x, y and z."""
    offset: Triple = (0.0, 0.0, 0.0)
    rotate: Triple = (0.0, 0.0, 0.0)

    @property
    def matrix(self) -> Matrix:
        """KiCad turns around x, then y, then z, each time the other way round."""
        m = IDENTITY
        for axis, angle in enumerate(self.rotate):
            m = multiply(_turn(axis, -angle), m)
        return (*m[:3], self.offset)  # type: ignore

    def __str__(self) -> str:
        return ("offset " + " / ".join(f"{v:g}" for v in self.offset) + " mm, rotation "
                + " / ".join(f"{v:g}" for v in self.rotate) + "°")


@dataclass(frozen=True)
class Verdict:
    current: float                       # share of the pads under a contact, as it is
    best: float                          # the same, for ``placement``
    placement: Optional[Placement]       # None: nothing to correct, or nothing found
    sure: bool = False
    note: str = ""


def _turn(axis: int, degrees: float) -> Matrix:
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    if degrees % 90 == 0:
        c, s = float(round(c)), float(round(s))
    if axis == 0:
        return ((1, 0, 0), (0, c, s), (0, -s, c), (0, 0, 0))
    if axis == 1:
        return ((c, 0, -s), (0, 1, 0), (s, 0, c), (0, 0, 0))
    return ((c, s, 0), (-s, c, 0), (0, 0, 1), (0, 0, 0))


def _rotations() -> List[Triple]:
    """The 24 ways to lay a box, the simplest angles first."""
    seen, out = set(), []
    angles = (0.0, -90.0, 90.0, 180.0)
    every = [(x, y, z) for x in angles for y in angles for z in angles]
    for r in sorted(every, key=lambda r: (sum(1 for a in r if a), sum(abs(a) for a in r))):
        m = Placement(rotate=r).matrix[:3]
        if m not in seen:
            seen.add(m)
            out.append(r)
    return out


class _Fit(NamedTuple):
    """What a placement gives. The first three are compared, in this order."""
    touched: float                   # share of the pads that have a contact or a pin
    filled: float                    # share of the plated holes that have a pin
    inside: float                    # share of the contacts that fall on a pad
    level: float                     # height of the board in the model
    tip: float                       # height of the end of the shortest pin
    shift: Tuple[float, float]       # what would centre the pins in the holes


class _Pads:
    """Finds the pad under a point (y pointing up, like the 3D view)."""
    CELL = 1.0

    def __init__(self, pads: Sequence[Pad]):
        pads = [p for p in pads if not p.hole or min(p.hole.width, p.hole.height) >= VIA]
        bare = [p for p in pads if p.kind == "np_thru_hole"]
        holes = [p for p in pads if p.hole and p.kind != "np_thru_hole"]
        flat = [p for p in pads if not p.hole and p.kind != "np_thru_hole"
                and not any(_within(p.box, *h.box.center) for h in holes)]
        self.holes, self.count = len(holes), len(holes) + len(flat)     # then the bare holes
        self.boxes = [Box(b.x1, -b.y2, b.x2, -b.y1).grown(REACH)
                      for b in (p.box for p in holes + flat + bare)]
        self.drills = [Box(h.x1, -h.y2, h.x2, -h.y1).grown(REACH) for h in (p.hole for p in holes)]
        self.cells: Dict[Tuple[int, int], List[int]] = {}
        for i, b in enumerate(self.boxes):
            for cx in range(int(b.x1 // self.CELL), int(b.x2 // self.CELL) + 1):
                for cy in range(int(b.y1 // self.CELL), int(b.y2 // self.CELL) + 1):
                    self.cells.setdefault((cx, cy), []).append(i)

    def under(self, x: float, y: float) -> List[int]:
        return [i for i in self.cells.get((int(x // self.CELL), int(y // self.CELL)), ())
                if _within(self.boxes[i], x, y)]

    def fit(self, points: Sequence[Point], dx: float, dy: float, tight: bool = False) -> _Fit:
        """``points``: those of the model, the lowest first. ``tight``: what is over the copper
        of a hole, such as the shoulder of a pin, rests on the board."""
        level, below, contacts = None, {}, {}
        for x, y, z in points:
            x, y = x + dx, y + dy
            if level is not None and z > level + CONTACT:
                break
            pads = self.under(x, y)
            hole = next((i for i in pads if i >= self.count or i < self.holes
                         and (not tight or _within(self.drills[i], x, y))), None)
            if level is None and hole is not None:
                below.setdefault(hole, []).append((x, y, z))
                continue
            level = z if level is None else level
            contacts[round(x, 2), round(y, 2)] = [i for i in pads if i < self.count]
        if level is None:                    # all of it is over the holes
            level = points[-1][2]
        deep = {i: [p for p in part if p[2] < level - PIN] for i, part in below.items()}
        pins = {i: part for i, part in deep.items() if part and i < self.holes}
        moves = [_between(Box.around(p[:2] for p in part), self.boxes[i].center)
                 for i, part in pins.items()] or [(0.0, 0.0)]
        inside = sum(map(bool, contacts.values())) / max(1, len(contacts))
        return _Fit(round(len(set(pins).union(*contacts.values())) / self.count, 3),
                    round(len(pins) / max(1, self.holes), 3),
                    round(inside, 2) if self.count > self.holes else 1.0, level,
                    max((part[0][2] for part in pins.values()), default=0.0),
                    (sum(m[0] for m in moves) / len(moves), sum(m[1] for m in moves) / len(moves)))


def _within(b: Box, x: float, y: float) -> bool:
    return b.x1 <= x <= b.x2 and b.y1 <= y <= b.y2


def _between(box: Box, center: Tuple[float, float]) -> Tuple[float, float]:
    """The move that puts the middle of a box on ``center``."""
    return center[0] - box.center[0], center[1] - box.center[1]


def _lowest_first(m: Matrix, points: Sequence[Point]) -> List[Point]:
    return sorted((apply(m, p) for p in points), key=lambda p: p[2])


def _volume(solid: Sequence[Point]) -> float:
    return math.prod(max(p[i] for p in solid) - min(p[i] for p in solid) for i in range(3))


def check(solids: Sequence[Sequence[Point]], pads: Sequence[Pad], body: Optional[Box],
          current: Placement) -> Verdict:
    """Is the model well placed? If not, where should it be? ``body``: outline of the
    component on the fabrication layer, if the footprint has one."""
    points = sorted({p for s in solids for p in s})
    target = _Pads(pads)
    if not target.count or not points:
        return Verdict(0, 0, None, note="no pad to compare with")
    outline = Box(body.x1, -body.y2, body.x2, -body.y1) if body else None
    now = target.fit(_lowest_first(current.matrix, points), 0, 0)
    # Pins may hold the component above the board, as long as they go through it.
    height_ok = abs(now.level) <= FLOATING or (now.filled == 1 and now.level > 0
                                               and now.tip < -PIN)

    # The outline on the fabrication layer is the one of the case, without the leads.
    case = max(solids, key=_volume)
    centers = [union(*target.boxes[:target.count]).center]
    if target.holes:
        centers.append(Box.around(b.center for b in target.boxes[:target.holes]).center)
    found: List[Tuple[Tuple[float, ...], Placement]] = []
    for rotate in _rotations():
        m = Placement(rotate=rotate).matrix
        turned = _lowest_first(m, points)
        parts = [Box.around(apply(m, p)[:2] for p in part) for part in (case, points)]
        touch = Box.around(p[:2] for p in turned if p[2] <= turned[0][2] + CONTACT)
        moves = [current.offset[:2]] + [_between(p, outline.center) for p in parts if outline]
        moves += [_between(touch, c) for c in centers]
        for dx, dy in moves:
            fit = target.fit(turned, dx, dy)
            if fit.filled:                       # the pins go in the middle of the holes
                x, y = dx + fit.shift[0], dy + fit.shift[1]
                centred = target.fit(turned, x, y)
                if centred[:3] >= fit[:3]:
                    dx, dy, fit = x, y, centred
            tight = target.fit(turned, dx, dy, True) if fit.filled else fit
            passes = tight[:3] == fit[:3]        # the pins are thin enough for the holes
            fit = tight if passes else fit
            far = min(outline.farthest_side(Box(p.x1 + dx, p.y1 + dy, p.x2 + dx, p.y2 + dy))
                      for p in parts) if outline and target.holes else 0
            offset = (round(dx, 3) + 0.0, round(dy, 3) + 0.0, round(-fit.level, 3) + 0.0)
            found.append(((*fit[:3], passes, -far), Placement(offset, rotate)))
    found.sort(key=lambda f: f[0], reverse=True)
    top = found[0][0]                        # the outline only tells equal ones apart
    best = [p for score, p in found if score[:4] == top[:4] and score[4] >= top[4] - SAME]
    if (now.touched >= top[0] - 0.02 and now.touched >= POOR and now.filled >= top[1] - 0.02
            and now.inside >= top[2] - 0.2 and height_ok):
        return Verdict(now.touched, now.touched, None)
    if target.holes and now[:2] >= top[:2]:
        x, y, z = current.offset
        lifted = Placement((x, y, round(z - now.level, 3) + 0.0), current.rotate)
        return Verdict(now.touched, now.touched, lifted, False,
                       "only the height looks wrong: check it")
    # Pins in every hole are enough. Without any pin in the holes, it takes more contacts.
    if top[1] < 1 and top[0] < (POOR if top[1] or not target.holes else GOOD):
        return Verdict(now.touched, top[0], None, note="not checked: the contacts of the model do "
                                                       "not match the pads")
    # A square package fits in four ways: only its marks, or the current angle, can tell.
    same_angle = [p for p in best if p.rotate == current.rotate]
    chosen, note = (same_angle or best)[0], ""
    sure = top[0] >= GOOD
    if not same_angle and len({p.rotate for p in best}) > 1:
        marked = [p for p in best if _mark_is_at_pin_1(solids, pads, p)]
        if len({p.rotate for p in marked}) == 1:
            chosen = marked[0]
        else:
            sure, note = False, "several angles fit: check where pin 1 is"
    return Verdict(now.touched, top[0], chosen, sure, note)


def _mark_is_at_pin_1(solids, pads: Sequence[Pad], placement: Placement) -> bool:
    """A small flat solid on top of the model shows pin 1."""
    first = next((p.box.center for p in pads if p.number in ("1", "A1")), None)
    if first is None:
        return False
    m = placement.matrix
    placed = [[apply(m, p) for p in s] for s in solids]
    whole = Box.around((p[0], p[1]) for s in placed for p in s)
    top = max(p[2] for s in placed for p in s)
    marks = [b for s in placed if min(p[2] for p in s) >= top - 0.1
             for b in [Box.around((p[0], p[1]) for p in s)]
             if b.width < whole.width / 3 and b.height < whole.height / 3]
    if len(marks) != 1:
        return False
    x, y = marks[0].center
    cx, cy = whole.center
    corner_ok = (x - cx) * (first[0] - cx) > 0 or abs(first[0] - cx) < whole.width / 6
    return corner_ok and ((y - cy) * (-first[1] - cy) > 0
                          or abs(-first[1] - cy) < whole.height / 6)


def top_view(solids: Sequence[Sequence[Point]], pads: Sequence[Pad], placement: Placement) -> bytes:
    """Drawing (SVG) of the model over the pads, seen from above."""
    m = placement.matrix
    outlines = []
    for s in solids:
        placed = [apply(m, p) for p in s]
        outlines.append((max(p[2] for p in placed), _hull([(p[0], -p[1]) for p in placed])))
    outlines.sort(key=lambda o: o[0])
    view = Box.around([p for _, o in outlines for p in o]
                      + [c for p in pads for c in p.box.corners]).grown(0.5)
    scale = 400 / max(view.width, view.height, 0.1)

    def polygon(pts, style):
        text = " ".join(f"{(x - view.x1) * scale:.1f},{(y - view.y1) * scale:.1f}" for x, y in pts)
        return f'<polygon points="{text}" {style}/>'

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{view.width * scale:.0f}" '
           f'height="{view.height * scale:.0f}">']
    out += [polygon(o, 'fill="#8fa3b8" fill-opacity="0.55" stroke="#dfe7ef" stroke-width="1"')
            for _, o in outlines if len(o) > 2]
    out += [polygon(p.box.corners, 'fill="#c83434" fill-opacity="0.55" stroke="#ff7a6a" '
                                   'stroke-width="1.5"') for p in pads]
    return ("\n".join(out) + "\n</svg>\n").encode()


def _hull(points: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def half(seq):
        chain: List[Tuple[float, float]] = []
        for p in seq:
            while len(chain) > 1 and (
                    (chain[-1][0] - chain[-2][0]) * (p[1] - chain[-2][1])
                    - (chain[-1][1] - chain[-2][1]) * (p[0] - chain[-2][0])) <= 0:
                chain.pop()
            chain.append(p)
        return chain[:-1]

    return half(pts) + half(reversed(pts))
