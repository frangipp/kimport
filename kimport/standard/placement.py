"""Finds how to put a 3D model on its footprint.

The places where the model touches the board must fall on the pads. Every way of laying the
model on one of its faces is tried, and the one that puts the most pads under a contact
wins. The current placement is kept when it is as good.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from kimport.kicad.geometry import Box, Pad
from kimport.standard.step_model import IDENTITY, Matrix, Point, apply, multiply

Triple = Tuple[float, float, float]
Face = Tuple[Box, List[Tuple[float, float]]]      # outline and corners of a contact

CONTACT = 0.03          # height above the lowest point that still touches the board
REACH = 0.05            # a contact this far outside a pad still counts
GOOD = 0.9              # share of the pads to reach for a placement to be trusted
POOR = 0.6              # below this, nothing is proposed
LARGER = 2              # a contact face up to this many times its pad may be the one of the pad
FLOATING = 0.05         # height error that is worth correcting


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


class _Pads:
    """Finds the pad under a point (y pointing up, like the 3D view)."""
    CELL = 1.0

    def __init__(self, pads: Sequence[Pad]):
        self.boxes = [Box(p.box.x1, -p.box.y2, p.box.x2, -p.box.y1).grown(REACH) for p in pads]
        self.cells: Dict[Tuple[int, int], List[int]] = {}
        for i, b in enumerate(self.boxes):
            for cx in range(int(b.x1 // self.CELL), int(b.x2 // self.CELL) + 1):
                for cy in range(int(b.y1 // self.CELL), int(b.y2 // self.CELL) + 1):
                    self.cells.setdefault((cx, cy), []).append(i)

    def under(self, x: float, y: float) -> List[int]:
        return [i for i in self.cells.get((int(x // self.CELL), int(y // self.CELL)), ())
                if self.boxes[i].x1 <= x <= self.boxes[i].x2
                and self.boxes[i].y1 <= y <= self.boxes[i].y2]

    def score(self, points: Sequence[Tuple[float, float]], faces: Sequence[Face],
              dx: float, dy: float) -> Tuple[float, float]:
        """Share of the pads touched, share of the points that fall on a pad. The corners of a
        face larger than its pad are all beside it: its centre is then looked at."""
        hits = [self.under(x + dx, y + dy) for x, y in points]
        for face, corners in faces:
            if any(self.under(x + dx, y + dy) for x, y in corners):
                continue
            x, y = face.center
            hits.append([i for i in self.under(x + dx, y + dy)
                         if face.width <= LARGER * self.boxes[i].width
                         and face.height <= LARGER * self.boxes[i].height])
        touched = {i for hit in hits for i in hit}
        return len(touched) / len(self.boxes), sum(map(bool, hits)) / max(1, len(hits))


def _volume(solid: Sequence[Point]) -> float:
    return math.prod(max(p[i] for p in solid) - min(p[i] for p in solid) for i in range(3))


def _contacts(points: Sequence[Point]) -> Tuple[List[Tuple[float, float]], float]:
    low = min(p[2] for p in points)
    return sorted({(round(p[0], 2), round(p[1], 2)) for p in points if p[2] <= low + CONTACT}), low


def _faces(parts: Sequence[Sequence[int]], points: Sequence[Point], low: float) -> List[Face]:
    """Where each solid touches the board. ``parts``: places of its corners in ``points``."""
    out = []
    for part in parts:
        corners = [points[i][:2] for i in part if points[i][2] <= low + CONTACT]
        box = Box.around(corners)
        if box is not None and min(box.width, box.height) > CONTACT:
            out.append((box, corners))
    return out


def check(solids: Sequence[Sequence[Point]], pads: Sequence[Pad], body: Optional[Box],
          current: Placement) -> Verdict:
    """Is the model well placed? If not, where should it be? ``body``: outline of the
    component on the fabrication layer, if the footprint has one."""
    pads = [p for p in pads if p.kind != "np_thru_hole"]
    points = sorted({p for s in solids for p in s})
    if not pads or not points:
        return Verdict(0, 0, None, note="no pad to compare with")
    if any(p.kind == "thru_hole" for p in pads):
        return Verdict(0, 0, None, note="not checked: the component has through-hole pads")
    target = _Pads(pads)
    where = {p: i for i, p in enumerate(points)}
    parts = [sorted({where[p] for p in s}) for s in solids]
    pad_box = Box.around(c for b in target.boxes for c in b.corners)

    m = current.matrix
    placed = [apply(m, p) for p in points]
    contacts, low = _contacts(placed)
    now, now_inside = target.score(contacts, _faces(parts, placed, low), 0, 0)
    height_ok = abs(low) <= FLOATING

    # The outline on the fabrication layer is the one of the case, without the leads.
    case = max(solids, key=_volume)
    found: List[Tuple[Tuple[float, float], Placement]] = []
    for rotate in _rotations():
        m = Placement(rotate=rotate).matrix
        turned = [apply(m, p) for p in points]
        contacts, bottom = _contacts(turned)
        faces = _faces(parts, turned, bottom)
        moves = [(current.offset[0], current.offset[1])]
        if body is not None:
            cx, cy = body.center
            for part in ([apply(m, p) for p in case], turned):
                x, y = Box.around(p[:2] for p in part).center
                moves.append((cx - x, -cy - y))
        touch = Box.around(contacts)
        moves.append((pad_box.center[0] - touch.center[0], pad_box.center[1] - touch.center[1]))
        for dx, dy in moves:
            touched, inside = target.score(contacts, faces, dx, dy)
            offset = (round(dx, 3) + 0.0, round(dy, 3) + 0.0, round(-bottom, 3) + 0.0)
            found.append(((round(touched, 3), round(inside, 2)), Placement(offset, rotate)))
    top = max(score for score, _ in found)
    best = [p for score, p in found if score == top]
    if now >= top[0] - 0.02 and now >= POOR and now_inside >= top[1] - 0.2 and height_ok:
        return Verdict(now, now, None)
    if top[0] < POOR:
        return Verdict(now, top[0], None, note="not checked: the contacts of the model do not "
                                               "match the pads")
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
    return Verdict(now, top[0], chosen, sure, note)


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
