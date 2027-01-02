"""A footprint and its 3D model, as KiCad builds them: the small boards given to ``kicad-cli``,
and the triangles of the GLB files (binary glTF) it makes from them.

There are two boards: one with the pads, one with the 3D model alone. KiCad needs several seconds
to read a large model, which is the same wherever the footprint puts it: it is read once, then
put in its place here.

Only the GLB files of KiCad are read: triangles with one normal per corner, plain colours.
Coordinates are those of the file: x to the right, y up from the board, z to the bottom edge.
"""

from __future__ import annotations

import copy
import json
import struct
from array import array
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

from kimport.kicad import geometry as geo
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node, QStr, find, head

Colour = Tuple[float, float, float, float]         # red, green, blue, opacity: 0 to 1
Matrix = Tuple[float, ...]                         # 16 numbers, column by column
IDENTITY: Matrix = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
THICKNESS, THINNEST = 1.6, 0.4                     # of the board, in mm
# KiCad lays the solder mask at these heights, from the bottom and from the thickness of the
# board, and leaves a gap between it and the board.
MASK_BOTTOM, MASK_TOP = -0.05, -0.04
MODEL_LEVEL = -0.005                               # where it lays the models, from the thickness
EDGE_COLOUR = (0.67, 0.70, 0.57, 1.0)              # like the board
LAYERS = ((0, "F.Cu", "signal"), (2, "B.Cu", "signal"), (5, "F.SilkS", "user"),
          (7, "B.SilkS", "user"), (1, "F.Mask", "user"), (3, "B.Mask", "user"),
          (25, "Edge.Cuts", "user"), (35, "F.Fab", "user"))


class SceneError(ValueError):
    """The file cannot be shown."""


def board_around(fp: Node) -> Node:
    """A board just large enough for a footprint, without its 3D model. The texts are left out:
    the edge of the board would cut them."""
    fp = copy.deepcopy([n for n in fp if head(n) not in ("property", "fp_text", "model")])
    box = geo.union(geo.body_box(fp), geo.pads_box(fp),
                    geo.shapes_box(geo.shapes(fp, "F.SilkS"))) or geo.Box(-1, -1, 1, 1)
    # The real thickness shows how far the pins go through. Without pins, a tiny part would
    # stand on a block.
    pins = any(p.kind.endswith("thru_hole") for p in geo.pads(fp))
    thickness = THICKNESS if pins else max(THINNEST, min(THICKNESS, 0.12 * box.longest))
    return _board(fp, thickness, box.grown(max(0.3, 0.1 * box.longest)))


def board_of_model(fp: Node, model: str) -> Node:
    """A board with nothing but the 3D file ``model``, at the scale the footprint gives it, but
    neither moved nor turned: ``model_place`` tells where it goes."""
    alone: Node = ["footprint", QStr("model"), ["layer", QStr("F.Cu")],
                   *copy.deepcopy(ki.footprint_models(fp)[:1])]
    ki.set_model(alone, model)
    ki.place_model(alone, model, (0, 0, 0), (0, 0, 0))
    return _board(alone, THICKNESS, geo.Box(-1, -1, 1, 1))


def _board(fp: Node, thickness: float, box: geo.Box) -> Node:
    return ["kicad_pcb", ["version", "20241229"], ["generator", QStr(ki.GENERATOR)],
            ["general", ["thickness", geo.fmt(thickness)]],
            ["layers", *([str(i), QStr(name), kind] for i, name, kind in LAYERS)],
            fp,
            ["gr_rect", ["start", geo.fmt(box.x1), geo.fmt(box.y1)],
             ["end", geo.fmt(box.x2), geo.fmt(box.y2)],
             ["stroke", ["width", "0.05"], ["type", "solid"]], ["fill", "no"],
             ["layer", QStr("Edge.Cuts")]]]


@dataclass(frozen=True)
class Mesh:
    """Triangles of one colour. The numbers are packed, ready for the graphics card."""
    colour: Colour
    matrix: Matrix
    points: bytes              # 3 floats per corner
    normals: bytes             # 3 floats per corner
    corners: bytes             # 3 numbers (32 bits) per triangle
    height: float              # of its middle, above the bottom of the board
    one_sided: bool = False    # drawn only where it faces the user


@dataclass(frozen=True)
class Scene:
    meshes: List[Mesh]
    low: Tuple[float, float, float]
    high: Tuple[float, float, float]


def thickness_of(board: Node) -> float:
    return geo.numbers(find(find(board, "general"), "thickness"))[0]


def model_place(axes: Sequence[Sequence[float]], board: Node) -> Matrix:
    """Where the model of ``board_of_model`` goes on ``board``. ``axes``: what the footprint does
    to it, as the x, y and z axes then the origin, in mm, z up from the board."""
    def turned(v: Sequence[float], unit: float = 1.0) -> Tuple[float, ...]:
        return v[0] * unit, v[2] * unit, -v[1] * unit          # y up, like the file

    x, y, z, origin = axes
    place = (*turned(x), 0, *turned(z), 0, *turned(y, -1), 0, *turned(origin, 1 / 1000), 1)
    return multiply(_raised(thickness_of(board) + MODEL_LEVEL),
                    multiply(place, _raised(-THICKNESS - MODEL_LEVEL)))


def _raised(height: float) -> Matrix:
    return (*IDENTITY[:13], height / 1000, *IDENTITY[14:])


def together(first: Scene, second: Scene) -> Scene:
    return Scene(first.meshes + second.meshes,
                 tuple(map(min, first.low, second.low)),  # type: ignore
                 tuple(map(max, first.high, second.high)))  # type: ignore


def board_edge(board: Node) -> Mesh:
    """The four sides of a board made by ``board_around``, up to the solder mask. Without them,
    the mask of a small board seems to float over nothing.

    They go a little past the mask, or a dotted line shows between the two. ``one_sided``: so
    the sides behind the board do not stick out of the mask."""
    rect = find(board, "gr_rect")
    out, over = 0.001, 0.005                       # in front of the sides made by KiCad
    (x1, y1), (x2, y2) = (geo.numbers(find(rect, end)) for end in ("start", "end"))
    x1, y1, x2, y2 = x1 - out, y1 - out, x2 + out, y2 + out
    low = MASK_BOTTOM - over
    high = thickness_of(board) + MASK_TOP + over
    points, normals, corners = array("f"), array("f"), array("I")
    for (ax, ay), (bx, by), normal in (((x1, y2), (x2, y2), (0, 0, 1)), ((x2, y2), (x2, y1), (1, 0, 0)),
                                       ((x2, y1), (x1, y1), (0, 0, -1)), ((x1, y1), (x1, y2), (-1, 0, 0))):
        first = len(points) // 3
        for x, y, z in ((ax, low, ay), (bx, low, by), (bx, high, by), (ax, high, ay)):
            points.extend((x / 1000, y / 1000, z / 1000))      # metres, like KiCad
            normals.extend(normal)
        corners.extend(first + i for i in (0, 1, 2, 0, 2, 3))
    return Mesh(EDGE_COLOUR, IDENTITY, points.tobytes(), normals.tobytes(), corners.tobytes(),
                (low + high) / 2000, one_sided=True)


def read_glb(data: bytes, place: Matrix = IDENTITY) -> Scene:
    """``place``: where to put all of it."""
    try:
        return _Reader(data).scene(place)
    except (KeyError, IndexError, TypeError, ValueError, struct.error, RecursionError) as e:
        raise SceneError(f"unexpected 3D file: {e or type(e).__name__}") from e


class _Reader:
    def __init__(self, data: bytes):
        magic, version, _ = struct.unpack_from("<4sII", data)
        if magic != b"glTF" or version != 2:
            raise SceneError("not a GLB file")
        size, kind = struct.unpack_from("<I4s", data, 12)
        if kind != b"JSON":
            raise SceneError("no description")
        self.doc = json.loads(data[20:20 + size])
        self.binary = memoryview(data)[20 + size + 8:]
        self.meshes: List[Mesh] = []
        self.bounds: List[Tuple[float, float, float]] = []

    def scene(self, place: Matrix) -> Scene:
        for node in self.doc["scenes"][self.doc.get("scene", 0)]["nodes"]:
            self._node(node, place)
        if not self.meshes:
            raise SceneError("nothing to show")
        axes = list(zip(*self.bounds))
        return Scene(self.meshes, tuple(map(min, axes)), tuple(map(max, axes)))  # type: ignore

    def _node(self, i: int, above: Matrix) -> None:
        node = self.doc["nodes"][i]
        matrix = multiply(above, _placement(node))
        if "mesh" in node:
            self._mesh(self.doc["meshes"][node["mesh"]], matrix)
        for child in node.get("children", ()):
            self._node(child, matrix)

    def _mesh(self, mesh: dict, matrix: Matrix) -> None:
        """Put together the faces of the same colour: a model has thousands of them."""
        faces: Dict[int, List[dict]] = {}
        for face in mesh["primitives"]:
            if face.get("mode", 4) == 4:               # triangles
                faces.setdefault(face.get("material", -1), []).append(face)
        for material, same in faces.items():
            first_bound = len(self.bounds)
            points, normals, corners = bytearray(), bytearray(), array("I")
            for face in same:
                first = len(points) // 12
                place = self.doc["accessors"][face["attributes"]["POSITION"]]
                points += self._numbers(place, 5126, "VEC3", 12)
                normals += self._numbers(self.doc["accessors"][face["attributes"]["NORMAL"]],
                                         5126, "VEC3", 12)
                corners.extend(first + c for c in self._corners(face["indices"]))
                self.bounds += [_apply(matrix, (x, y, z)) for x in (place["min"][0], place["max"][0])
                                for y in (place["min"][1], place["max"][1])
                                for z in (place["min"][2], place["max"][2])]
            if len(normals) != len(points) or (corners and max(corners) >= len(points) // 12):
                raise SceneError("damaged triangles")  # would be read out of the memory
            heights = [y for _, y, _ in self.bounds[first_bound:]]
            colour = self._colour(material)
            if max(heights) - min(heights) < 1e-7:
                # A sheet laid on the board: solder mask or silkscreen. KiCad makes it a little
                # transparent, and the vias that the mask covers would show through it.
                colour = (*colour[:3], 1.0)
            self.meshes.append(Mesh(colour, matrix, bytes(points),
                                    bytes(normals), corners.tobytes(),
                                    (min(heights) + max(heights)) / 2))

    def _corners(self, i: int) -> Sequence[int]:
        accessor = self.doc["accessors"][i]
        code, size = {5121: ("B", 1), 5123: ("H", 2), 5125: ("I", 4)}[accessor["componentType"]]
        out = array(code)
        out.frombytes(self._numbers(accessor, accessor["componentType"], "SCALAR", size))
        return out

    def _numbers(self, accessor: dict, component: int, kind: str, size: int) -> memoryview:
        view = self.doc["bufferViews"][accessor["bufferView"]]
        if (accessor["componentType"], accessor["type"]) != (component, kind) \
                or view.get("byteStride", size) != size:
            raise SceneError("unknown layout")
        start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        end = start + accessor["count"] * size
        if start < 0 or end > len(self.binary):
            raise SceneError("the file is cut")
        return self.binary[start:end]

    def _colour(self, material: int) -> Colour:
        """Colour on screen: the file gives the quantity of light."""
        if material < 0:
            return (0.7, 0.7, 0.7, 1.0)
        look = self.doc["materials"][material].get("pbrMetallicRoughness", {})
        r, g, b, opacity = look.get("baseColorFactor", (1, 1, 1, 1))
        return (*(max(0.0, min(1.0, v)) ** (1 / 2.2) for v in (r, g, b)), opacity)  # type: ignore


def multiply(a: Matrix, b: Matrix) -> Matrix:
    """The transformation doing ``b``, then ``a``."""
    return tuple(sum(a[k * 4 + row] * b[col * 4 + k] for k in range(4))
                 for col in range(4) for row in range(4))


def _apply(m: Matrix, p: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return tuple(m[i] * p[0] + m[4 + i] * p[1] + m[8 + i] * p[2] + m[12 + i]  # type: ignore
                 for i in range(3))


def _placement(node: dict) -> Matrix:
    if "matrix" in node:
        return tuple(node["matrix"])
    (x, y, z, w), (tx, ty, tz) = node.get("rotation", (0, 0, 0, 1)), node.get("translation", (0, 0, 0))
    sx, sy, sz = node.get("scale", (1, 1, 1))
    return (sx * (1 - 2 * (y * y + z * z)), sx * 2 * (x * y + z * w), sx * 2 * (x * z - y * w), 0,
            sy * 2 * (x * y - z * w), sy * (1 - 2 * (x * x + z * z)), sy * 2 * (y * z + x * w), 0,
            sz * 2 * (x * z + y * w), sz * 2 * (y * z - x * w), sz * (1 - 2 * (x * x + y * y)), 0,
            tx, ty, tz, 1)
