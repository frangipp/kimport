"""3D view: the board given to KiCad, the triangles read from its answer, the window."""

import copy
import ctypes
import json
import struct
import time
from dataclasses import replace

import pytest

import fixtures as fx
from kimport.kicad import geometry as geo
from kimport.kicad import items as ki
from kimport.kicad.scene import (IDENTITY, MASK_BOTTOM, MASK_TOP, Mesh, Scene, SceneError,
                                 board_around, board_edge, board_of_model, read_glb)
from kimport.kicad.sexpr import dumps, find, parse


def glb(nodes, colour=(1, 0.5, 0, 1), corners=(0, 1, 2)) -> bytes:
    """A GLB file with one triangle, 1 wide along x and 2 high along y, in two faces."""
    points = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 2, 0)
    binary = points + struct.pack("<9f", *(0, 0, 1) * 3) + struct.pack("<3H", *corners) + b"\0\0"
    face = {"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2, "material": 0}
    doc = json.dumps({
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes, "meshes": [{"primitives": [face] * 2}],
        "materials": [{"pbrMetallicRoughness": {"baseColorFactor": colour}}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
             "min": [0, 0, 0], "max": [1, 2, 0]},
            {"bufferView": 0, "byteOffset": 36, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"}],
        "bufferViews": [{"buffer": 0, "byteLength": 72, "byteStride": 12},
                        {"buffer": 0, "byteOffset": 72, "byteLength": 6}]}).encode()
    doc += b" " * (-len(doc) % 4)
    return (struct.pack("<4sII", b"glTF", 2, 28 + len(doc) + len(binary))
            + struct.pack("<I4s", len(doc), b"JSON") + doc
            + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def test_triangles_of_one_colour_are_put_together_and_placed():
    half = 0.5 ** 0.5
    scene = read_glb(glb([{"children": [1], "translation": [10, 0, 0]},
                          {"mesh": 0, "rotation": [0, 0, half, half], "scale": [2, 2, 2]}]))
    (mesh,) = scene.meshes
    assert struct.unpack("<6I", mesh.corners) == (0, 1, 2, 3, 4, 5)
    assert round(mesh.height, 6) == 1
    assert len(mesh.points) == len(mesh.normals) == 6 * 12
    assert mesh.colour[0] == 1 and 0.7 < mesh.colour[1] < 0.75 and mesh.colour[2] == 0
    # Twice as large, a quarter of a turn around z, then moved.
    assert [round(v, 6) for v in (*scene.low, *scene.high)] == [6, 0, 0, 10, 2, 0]


def test_the_solder_mask_hides_the_vias_under_it():
    """KiCad makes it a little transparent. A clear part of the model stays clear."""
    half = 0.5 ** 0.5
    laid = {"mesh": 0, "rotation": [half, 0, 0, half]}       # on the board
    clear = (0.08, 0.2, 0.14, 0.83)
    assert read_glb(glb([laid], clear)).meshes[0].colour[3] == 1
    assert read_glb(glb([{"mesh": 0}], clear)).meshes[0].colour[3] == 0.83


@pytest.mark.parametrize("data", [
    b"", b"rubbish" * 9, glb([{"mesh": 0}])[:-60], glb([{"mesh": 0}], corners=(0, 1, 3)),
    glb([{"children": [0]}]), glb([{"name": "empty"}])])
def test_a_damaged_file_is_refused(data):
    """Its numbers go to the graphics card, which checks nothing."""
    with pytest.raises(SceneError):
        read_glb(data)


def test_the_board_holds_the_footprint_as_it_is():
    fp = parse(fx.fp("SOT", "x/old.step"))
    before = copy.deepcopy(fp)
    board = parse(dumps(board_around(fp)))
    inside = find(board, "footprint")
    assert fp == before and geo.pads(inside) == geo.pads(fp)
    assert ki.footprint_models(fp) and not ki.footprint_models(inside)       # on its own board
    assert find(inside, "property") is None and find(inside, "fp_line") is not None
    edge = find(board, "gr_rect")
    (x1, y1), (x2, y2) = geo.numbers(find(edge, "start")), geo.numbers(find(edge, "end"))
    assert all(x1 < p.box.x1 and y1 < p.box.y1 and x2 > p.box.x2 and y2 > p.box.y2
               for p in geo.pads(fp))


def test_the_model_alone_is_the_same_wherever_the_footprint_puts_it():
    """KiCad needs several seconds to read a large one: a fix must not make it start again."""
    fp = parse(fx.fp("SOT", "x/old.step"))
    first = dumps(board_of_model(fp, "a b/new.step"))
    ki.place_model(fp, "old.step", (1, 2, 3), (-90, 0, 90))
    assert dumps(board_of_model(fp, "a b/new.step")) == first
    ((_, path, *_),) = ki.footprint_models(find(parse(first), "footprint"))
    assert path == "a b/new.step" and not geo.pads(find(parse(first), "footprint"))
    ki.scale_model(fp, "old.step", 2)
    assert dumps(board_of_model(fp, "a b/new.step")) != first


def test_the_four_sides_of_the_board_are_drawn():
    board = board_around(parse(fx.fp("SOT")))
    edge = board_edge(board)
    points = list(zip(*[iter(struct.unpack("<48f", edge.points))] * 3))
    normals = list(zip(*[iter(struct.unpack("<48f", edge.normals))] * 3))
    corners = list(zip(*[iter(struct.unpack("<24I", edge.corners))] * 3))
    middle = [sum(axis) / len(points) for axis in zip(*points)]
    for a, b, c in corners:                                  # turned to the outside
        (ux, uy, uz), (vx, vy, vz) = ([q - p for p, q in zip(points[a], points[i])] for i in (b, c))
        facing = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
        assert sum(f * n for f, n in zip(facing, normals[a])) > 0
        assert sum((p - m) * n for p, m, n in zip(points[a], middle, normals[a])) > 0
    assert len(set(normals)) == 4 and edge.colour[3] == 1


# ------------------------------------------------------------------ the window
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'


@pytest.fixture
def dialog():
    wx = pytest.importorskip("wx")
    from window.controls import model_view
    if not model_view.available():
        pytest.skip("no OpenGL")
    app = wx.GetApp() or wx.App(False)
    frame = wx.Frame(None)
    dialog = model_view.ModelDialog(frame, "Part", SVG, wx.BLACK)
    yield dialog
    dialog.Destroy()
    frame.Destroy()
    app.ProcessPendingEvents()


def _enabled(dialog):
    return [name for name, button in dialog.buttons.items() if button.IsEnabled()]


def test_the_3d_view_and_the_2d_drawing_are_both_there(dialog):
    from window.controls.model_view import VIEWS
    views = [name for name, _ in VIEWS]
    assert dialog.message.IsShown() and _enabled(dialog) == ["2D drawing"]
    dialog.show_scene(read_glb(glb([{"mesh": 0}])))
    assert dialog.model.IsShown() and _enabled(dialog) == [*views, "2D drawing"]
    dialog._swap(dialog.flat)
    assert dialog.flat.IsShown() and not dialog.model.IsShown() and _enabled(dialog) == views
    dialog._look((0.0, 90.0))
    assert dialog.model.IsShown() and dialog.model.tilt == 90


def test_no_3d_view_is_told_and_the_drawing_stays(dialog):
    dialog.show_error("broken file")
    assert "broken file" in dialog.message.GetLabel() and dialog.message.IsShown()
    assert _enabled(dialog) == ["2D drawing"]


def test_the_view_turns_moves_and_zooms(dialog):
    model = dialog.model
    model.look((0.0, 0.0))
    model.drag(10, 10_000, turn=True)
    assert model.turn > 0 and model.tilt == 90              # never upside down
    model.zoom_at(2, 0.5, 0)
    assert model.zoom == 2 and model.shift == (-0.5, 0)      # 0.5 stays under the mouse
    model.zoom_at(1e9, 0, 0)
    assert model.zoom < 100
    model.look((0.0, 0.0))
    assert model.zoom == 1 and model.shift == (0, 0)


def _pixel(gl, x, y):
    """Red, green and blue of a point, from the bottom left corner."""
    found = (ctypes.c_ubyte * 4)()
    gl.glReadPixels(x, y, 1, 1, 0x1908, 0x1401, found)
    return tuple(found[:3])


def _painted(dialog, scene) -> bool:
    """Show a scene. False without a visible screen, as on the Windows machines of GitHub: no
    window is painted there, and no pixel can be read, but OpenGL takes the orders."""
    import wx
    painted = []                                             # by an ordinary panel: a screen
    plain = wx.Panel(dialog.GetParent())
    plain.Bind(wx.EVT_PAINT, lambda e: (wx.PaintDC(plain), painted.append(True)))
    dialog.GetParent().Show()
    dialog.Show()
    dialog.show_scene(scene)
    end = time.time() + 2
    while not (painted and dialog.model.drawn) and time.time() < end:
        wx.GetApp().Yield()
        time.sleep(0.01)
    return bool(painted)


def test_the_orthographic_view_is_kept_for_the_next_window(dialog, monkeypatch):
    import wx
    from window.controls.model_view import ModelDialog
    monkeypatch.setattr(ModelDialog, "orthographic", False)
    assert not dialog.model.orthographic and not dialog.ortho.IsShown()
    dialog.show_scene(read_glb(glb([{"mesh": 0}])))
    assert dialog.ortho.IsShown()
    dialog.ortho.SetValue(True)
    event = wx.CommandEvent(wx.wxEVT_CHECKBOX, dialog.ortho.GetId())
    event.SetInt(1)
    dialog.ortho.ProcessEvent(event)
    assert dialog.model.orthographic
    following = ModelDialog(dialog.GetParent(), "Other", None, wx.BLACK)
    assert following.model.orthographic and following.ortho.GetValue()
    following.Destroy()


@pytest.mark.parametrize("orthographic", [False, True])
def test_the_scene_is_drawn(dialog, orthographic):
    from window.controls import model_view
    from window.controls.theme import Dark
    model, gl = dialog.model, model_view._opengl()
    painted = _painted(dialog, read_glb(glb([{"mesh": 0}], colour=(1, 0, 0, 1))))
    model.look((0.0, 0.0))
    model.set_orthographic(orthographic)
    assert model.drawn == painted                            # drawn like any other window
    assert model.render() and gl.glGetError() == 0
    if painted:
        model._draw(gl)                                      # not shown yet: can be read
        scale = model.canvas.GetContentScaleFactor()
        width, height = (int(v * scale) for v in model.canvas.GetClientSize())
        assert _pixel(gl, 3, 3) == tuple(Dark.INPUT.Get(False))
        red, green, _ = _pixel(gl, int(width * 0.46), int(height * 0.4))
        assert red > 100 > green


@pytest.mark.parametrize("tilt", [35, -35])
def test_nothing_shows_through_the_outline_of_the_board(dialog, tilt):
    """No dot of the sides behind the board, nor of what is under the mask, along its edge."""
    from window.controls import model_view
    board = board_around(parse(fx.fp("SOT")))
    edge = replace(board_edge(board), colour=(1, 0, 0, 1))
    rect = find(board, "gr_rect")
    (x1, y1), (x2, y2) = geo.numbers(find(rect, "start")), geo.numbers(find(rect, "end"))
    thickness = geo.numbers(find(find(board, "general"), "thickness"))[0]
    height = thickness + MASK_TOP if tilt > 0 else MASK_BOTTOM
    sheet = [v / 1000 for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2)) for v in (x, height, y)]
    mask = Mesh((0, 1, 0, 1), IDENTITY, struct.pack("<12f", *sheet),
                struct.pack("<12f", *(0, 1 if tilt > 0 else -1, 0) * 4),
                struct.pack("<6I", 0, 1, 2, 0, 2, 3), height / 1000)
    model, gl = dialog.model, model_view._opengl()
    painted = _painted(dialog, Scene([mask, edge], (x1 / 1000, 0, y1 / 1000),
                                     (x2 / 1000, thickness / 1000, y2 / 1000)))
    assert model.render() and gl.glGetError() == 0
    if not painted:
        return
    scale = model.canvas.GetContentScaleFactor()
    width, height = (int(v * scale) for v in model.canvas.GetClientSize())
    seen = 0
    for turn in (-35, -50, 40, 130):          # two sides in front, two behind
        model.look((turn, tilt))
        model._draw(gl)
        found = (ctypes.c_ubyte * (4 * width * height))()
        gl.glReadPixels(0, 0, width, height, 0x1908, 0x1401, found)
        for x in range(0, width, 3):
            column = [found[4 * (y * width + x):4 * (y * width + x) + 3] for y in range(height)]
            green = [y for y, (r, g, b) in enumerate(column) if g > 80 and g > 2 * r]
            if len(green) > 20:
                seen += 1
                # the side in front is under the mask, or over it when seen from below
                inside = column[green[0]:green[-1] + 1]
                behind = column[green[-1] + 1:] if tilt > 0 else column[:green[0]]
                assert max(r for r, _, _ in inside) < 60 and max(r for r, _, _ in behind) < 60
                front = column[green[0] - 1] if tilt > 0 else column[green[-1] + 1]
                assert max(front) > 60                      # no gap between the two
    assert seen > 100


def test_the_graphics_card_is_freed_when_the_window_closes(dialog):
    """Not when Python wants to: it could be from another thread, which crashes on Windows."""
    import weakref
    dialog.GetParent().Show()
    dialog.Show()
    dialog.show_scene(read_glb(glb([{"mesh": 0}])))
    assert dialog.model.render()
    context = weakref.ref(dialog.model._context)
    model = dialog.model                                     # the garbage of a closed window
    dialog.Destroy()
    assert context() is None and model.scene is None
