"""Reads the shape of a STEP file, just enough to place it on a footprint: for each solid,
the points of its corners, in millimetres.

This is not a CAD kernel. Curved outlines count only through their end points and their
full circles. When a file is built in a way this module does not follow, it raises
:class:`StepError` rather than return a wrong shape.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Dict, List, Set, Tuple

Point = Tuple[float, float, float]
Matrix = Tuple[Point, Point, Point, Point]     # x, y and z axes, then the origin

IDENTITY: Matrix = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0, 0))
MAX_SIZE = 40 * 1024 * 1024

_ENTITY = re.compile(r"#(\d+)\s*=\s*((?:'[^']*'|[^';])*);")
_STRING = re.compile(r"'[^']*'")
_REF = re.compile(r"#(\d+)")
_NUMBER = re.compile(r"[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?")
_PREFIX = {"$": 1000.0, ".MILLI.": 1.0, ".CENTI.": 10.0, ".DECI.": 100.0, ".MICRO.": 0.001}
_SHAPE_KINDS = ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS", "SHELL_BASED_SURFACE_MODEL")


class StepError(ValueError):
    """The shape cannot be read."""


def apply(m: Matrix, p: Point) -> Point:
    return tuple(m[0][i] * p[0] + m[1][i] * p[1] + m[2][i] * p[2] + m[3][i]  # type: ignore
                 for i in range(3))


def multiply(a: Matrix, b: Matrix) -> Matrix:
    """The transformation doing ``b``, then ``a``."""
    turned = (a[0], a[1], a[2], (0.0, 0.0, 0.0))
    return (*(apply(turned, axis) for axis in b[:3]), apply(a, b[3]))  # type: ignore


def invert(m: Matrix) -> Matrix:
    """Inverse of a rotation followed by a move."""
    axes = tuple(tuple(m[c][r] for c in range(3)) for r in range(3))
    back = apply((*axes, (0.0, 0.0, 0.0)), m[3])  # type: ignore
    return (*axes, tuple(-v for v in back))  # type: ignore


def read_solids(path: Path) -> List[List[Point]]:
    """The points of each solid of the file, assembled, in millimetres."""
    path = Path(path)
    if path.stat().st_size > MAX_SIZE:
        raise StepError("the file is too large")
    return _Reader(path.read_text(encoding="latin-1")).solids()


class _Reader:
    def __init__(self, text: str):
        self.entities: Dict[int, str] = {}
        for m in _ENTITY.finditer(text):
            self.entities[int(m.group(1))] = _STRING.sub("''", m.group(2)).strip()
        self.kinds: Dict[str, List[int]] = {}
        for i, body in self.entities.items():
            self.kinds.setdefault(body.split("(", 1)[0].strip(), []).append(i)
        self._points: Dict[int, List[Point]] = {}

    def kind(self, i: int) -> str:
        return self.entities.get(i, "").split("(", 1)[0].strip()

    def refs(self, i: int) -> List[int]:
        return [int(r) for r in _REF.findall(self.entities.get(i, ""))]

    def numbers(self, i: int) -> List[float]:
        body = _REF.sub("", self.entities.get(i, "")).split("(", 1)[-1]
        return [float(n) for n in _NUMBER.findall(body)]

    # ------------------------------------------------------------ geometry
    def triple(self, i: int) -> Point:
        n = self.numbers(i)
        if len(n) != 3:
            raise StepError(f"unexpected point or direction #{i}")
        return (n[0], n[1], n[2])

    def placement(self, i: int) -> Matrix:
        """AXIS2_PLACEMENT_3D: origin, then optional z and x directions."""
        if self.kind(i) != "AXIS2_PLACEMENT_3D":
            raise StepError(f"unexpected placement #{i}")
        args = self.entities[i].split("(", 1)[1].rstrip(") ").split(",")[1:]
        ids = [int(a.strip()[1:]) if a.strip().startswith("#") else None for a in args]
        ids += [None] * (3 - len(ids))
        z = _unit(self.triple(ids[1])) if ids[1] else (0.0, 0.0, 1.0)
        x = self.triple(ids[2]) if ids[2] else ((1.0, 0.0, 0.0) if abs(z[0]) < 0.9
                                               else (0.0, 1.0, 0.0))
        d = sum(a * b for a, b in zip(x, z))
        x = _unit(tuple(a - d * b for a, b in zip(x, z)))  # type: ignore
        y = (z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0])
        return (x, y, z, self.triple(ids[0]))

    def points(self, shape: int) -> List[Point]:
        """Corners of a solid, and the outline of its full circles."""
        if shape in self._points:
            return self._points[shape]
        out: Set[Point] = set()
        seen, todo = {shape}, [shape]
        while todo:
            i = todo.pop()
            kind, refs = self.kind(i), self.refs(i)
            if kind == "VERTEX_POINT":
                out.add(self.triple(refs[0]))
                continue
            if kind == "EDGE_CURVE" and len(refs) >= 3 and refs[0] == refs[1]:
                out.update(self._circle(refs[2]))
            if kind in ("CARTESIAN_POINT", "DIRECTION", "VECTOR"):
                continue
            for r in refs:
                if r not in seen:
                    seen.add(r)
                    todo.append(r)
        self._points[shape] = sorted(out)
        return self._points[shape]

    def _circle(self, i: int) -> List[Point]:
        if self.kind(i) in ("SURFACE_CURVE", "SEAM_CURVE"):
            i = self.refs(i)[0]
        if self.kind(i) != "CIRCLE":
            return []
        m, r = self.placement(self.refs(i)[0]), self.numbers(i)[-1]
        return [apply(m, (r * math.cos(k * math.pi / 4), r * math.sin(k * math.pi / 4), 0.0))
                for k in range(8)]

    # ------------------------------------------------------------ assembly
    def unit(self, rep: int) -> float:
        """Millimetres in the length unit of a representation."""
        for context in self.refs(rep)[-1:]:
            for u in self.refs(context):
                if "LENGTH_UNIT" in self.entities.get(u, ""):
                    return self._length(u)
        raise StepError("unknown length unit")

    def _length(self, u: int, depth: int = 0) -> float:
        """Millimetres in a unit: metres with a prefix, or a number of another unit (inches,
        mils, and the millimetres of some CAD tools)."""
        body = self.entities.get(u, "")
        m = re.search(r"SI_UNIT\s*\(\s*(\$|\.\w+\.)\s*,\s*\.METRE\.", body)
        if m and m.group(1) in _PREFIX:
            return _PREFIX[m.group(1)]
        if "CONVERSION_BASED_UNIT" in body and depth < 3:
            for i in self.refs(u):
                if "MEASURE_WITH_UNIT" in self.entities.get(i, ""):
                    size, refs = self.numbers(i), self.refs(i)
                    if len(size) == 1 and size[0] > 0 and len(refs) == 1:
                        return size[0] * self._length(refs[0], depth + 1)
        raise StepError("unknown length unit")

    def _first_is_parent(self, relation: int, first: int, second: int,
                         same: Dict[int, Set[int]]) -> bool:
        """The two parts of an assembly come in either order, depending on the CAD tool.
        Only the product structure tells which one holds the other."""
        product = {}                                   # representation -> product
        for i in self.kinds.get("SHAPE_DEFINITION_REPRESENTATION", []):
            shape, rep = self.refs(i)[:2]
            for r in same.get(rep, ()):
                product[r] = self.refs(shape)[-1:]
        for i in self.kinds.get("CONTEXT_DEPENDENT_SHAPE_REPRESENTATION", []):
            refs = self.refs(i)
            if refs[0] != relation:
                continue
            for use in self.refs(refs[1]):
                if self.kind(use) == "NEXT_ASSEMBLY_USAGE_OCCURRENCE":
                    parent, child = self.refs(use)[:2]
                    if (product.get(first), product.get(second)) == ([child], [parent]):
                        return False
                    if (product.get(first), product.get(second)) == ([parent], [child]):
                        return True
        raise StepError("the structure of the assembly is unclear")

    def solids(self) -> List[List[Point]]:
        reps = [i for i, body in self.entities.items()
                if self.kind(i).endswith("SHAPE_REPRESENTATION")
                and self.kind(i) not in ("CONTEXT_DEPENDENT_SHAPE_REPRESENTATION",)]
        content: Dict[int, List[int]] = {r: [s for s in self.refs(r)[:-1]
                                             if self.kind(s) in _SHAPE_KINDS] for r in reps}
        if any(self.kind(s) == "MAPPED_ITEM" for r in reps for s in self.refs(r)):
            raise StepError("this kind of assembly is not supported")
        children: Dict[int, List[Tuple[int, Matrix]]] = {r: [] for r in reps}
        placed: Set[int] = set()
        same: Dict[int, Set[int]] = {r: {r} for r in reps}
        for i in self.kinds.get("SHAPE_REPRESENTATION_RELATIONSHIP", []):
            pair = [r for r in self.refs(i) if r in content]
            if len(pair) == 2:       # two views of one part
                merged = same[pair[0]] | same[pair[1]]
                for r in merged:
                    same[r] = merged
        for i in self.kinds.get("", []):
            body = self.entities[i]
            if "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION" not in body:
                continue
            refs = self.refs(i)
            pair = [r for r in refs if r in content]
            moves = [r for r in refs if self.kind(r) == "ITEM_DEFINED_TRANSFORMATION"]
            if len(pair) != 2 or len(moves) != 1:
                raise StepError("this kind of assembly is not supported")
            a, b = self.refs(moves[0])[:2]           # placements in the first and second one
            child, parent = pair
            if self._first_is_parent(i, *pair, same):
                child, parent, a, b = parent, child, b, a
            scale = self.unit(parent)
            move = multiply(self.placement(b), invert(self.placement(a)))
            move = (*move[:3], tuple(v * scale for v in move[3]))  # type: ignore
            children[parent].append((child, move))
            placed.update(same[child])
        out: List[List[Point]] = []
        done: Set[int] = set()

        def walk(rep: int, m: Matrix, depth: int) -> None:
            if depth > 20:
                raise StepError("the assembly refers to itself")
            for r in same[rep]:
                k = self.unit(r) if content[r] else 1.0
                for s in content[r]:
                    pts = [apply(m, (p[0] * k, p[1] * k, p[2] * k)) for p in self.points(s)]
                    if pts:
                        out.append(pts)
                for child, move in children[r]:
                    walk(child, multiply(m, move), depth + 1)

        # Some tools list the shape of a part a second time, outside of the assembly.
        used = {s for r in placed for s in content[r]}
        for r in reps:
            again = content[r] and used.issuperset(content[r])
            if r not in placed and r not in done and not again:
                done.update(same[r])
                walk(r, IDENTITY, 0)
        if not out:
            raise StepError("no solid found")
        return out


def _unit(v: Point) -> Point:
    n = math.sqrt(sum(a * a for a in v))
    if n < 1e-9:
        raise StepError("null direction")
    return (v[0] / n, v[1] / n, v[2] / n)
