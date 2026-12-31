"""3D view of a component, that the user turns with the mouse.

Drawn with OpenGL, through ``ctypes``: KiCad's Python has the drawing area (``wx.glcanvas``) but
not the ``OpenGL`` package. Only functions of OpenGL 1.1 are used, which every system has.
Where even that is missing, ``available()`` is False and the drawing from above is shown.
"""

from __future__ import annotations

import ctypes
import math
import platform
from typing import Callable, List, Optional, Tuple

import wx

from kimport.kicad.scene import Scene
from window.controls.drawings import SvgView
from window.controls.theme import Dark, dress, set_enabled

try:
    from wx import glcanvas
except ImportError:
    glcanvas = None

# Angles in degrees: around the vertical axis, then towards the user (90: from above).
VIEWS = (("3D", (-35.0, 35.0)), ("Top", (0.0, 90.0)), ("Bottom", (0.0, -90.0)),
         ("Front", (0.0, 0.0)), ("Side", (-90.0, 0.0)))
EYE = 5.0                      # distance of the eye, in radius of what is shown
CLOSEST, FARTHEST = 40.0, 0.4  # limits of the zoom

# Constants of OpenGL.
COLOR_AND_DEPTH = 0x4100
TRIANGLES, UNSIGNED_INT, FLOAT = 0x4, 0x1405, 0x1406
DEPTH_TEST, BLEND, LIGHTING, LIGHT0, LIGHT1 = 0xB71, 0xBE2, 0xB50, 0x4000, 0x4001
NORMALIZE, COLOR_MATERIAL, CULL_FACE = 0xBA1, 0xB57, 0xB44
MODELVIEW, PROJECTION = 0x1700, 0x1701
VERTEX_ARRAY, NORMAL_ARRAY = 0x8074, 0x8075
AMBIENT, DIFFUSE, SPECULAR, POSITION, SHININESS = 0x1200, 0x1201, 0x1202, 0x1203, 0x1601
FRONT_AND_BACK, LIGHT_MODEL_TWO_SIDE, LIGHT_MODEL_AMBIENT = 0x408, 0xB52, 0xB53
SRC_ALPHA, ONE_MINUS_SRC_ALPHA, COMPILE = 0x302, 0x303, 0x1300

_I, _F, _D, _P = ctypes.c_int, ctypes.c_float, ctypes.c_double, ctypes.c_void_p
_FUNCTIONS = {
    "glViewport": (_I,) * 4, "glClearColor": (_F,) * 4, "glClear": (_I,),
    "glEnable": (_I,), "glDisable": (_I,), "glBlendFunc": (_I, _I), "glDepthMask": (ctypes.c_ubyte,),
    "glMatrixMode": (_I,), "glLoadIdentity": (), "glFrustum": (_D,) * 6,
    "glOrtho": (_D,) * 6,
    "glTranslatef": (_F,) * 3, "glRotatef": (_F,) * 4, "glScalef": (_F,) * 3,
    "glMultMatrixf": (_P,), "glPushMatrix": (), "glPopMatrix": (),
    "glLightfv": (_I, _I, _P), "glLightModelfv": (_I, _P), "glLightModeli": (_I, _I),
    "glMaterialfv": (_I, _I, _P), "glMaterialf": (_I, _I, _F), "glColor4f": (_F,) * 4,
    "glEnableClientState": (_I,), "glVertexPointer": (_I, _I, _I, _P),
    "glNormalPointer": (_I, _I, _P), "glDrawElements": (_I, _I, _I, _P),
    "glGenLists": (_I,), "glNewList": (_I, _I), "glEndList": (), "glCallList": (_I,),
    "glDeleteLists": (_I, _I),
}
_library = None


def _opengl():
    """The OpenGL library of the system. Raises OSError or AttributeError if there is none."""
    global _library
    if _library is None:
        system = platform.system()
        if system == "Windows":
            found = ctypes.WinDLL("opengl32")
        elif system == "Darwin":
            found = ctypes.CDLL("/System/Library/Frameworks/OpenGL.framework/OpenGL")
        else:
            found = ctypes.CDLL("libGL.so.1")
        for name, types in _FUNCTIONS.items():
            function = getattr(found, name)
            function.argtypes, function.restype = types, None
        found.glGenLists.restype = ctypes.c_uint
        _library = found
    return _library


def available() -> bool:
    if glcanvas is None:
        return False
    try:
        _opengl()
    except (OSError, AttributeError):
        return False
    return True


def _floats(*values):
    return (ctypes.c_float * len(values))(*values)


class ModelView(wx.Panel):
    """The scene, turned by dragging, moved with the right button, zoomed with the wheel.
    ``on_fail`` is called if the graphics card refuses to draw."""

    def __init__(self, parent, on_fail: Callable[[], None]):
        super().__init__(parent)
        self.on_fail = on_fail
        self.scene: Optional[Scene] = None
        self.drawn = False                     # the scene was drawn at least once
        self.orthographic = False                      # orthographic: no perspective
        self._lists: List[int] = []            # what is solid, then each clear mesh, bottom first
        self._context = None
        self._drag: Optional[wx.Point] = None
        self.look(VIEWS[0][1])
        self.canvas = self._make_canvas()
        box = wx.BoxSizer(wx.VERTICAL)
        box.Add(self.canvas, 1, wx.EXPAND)
        self.SetSizer(box)
        canvas = self.canvas
        canvas.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        canvas.SetCursor(wx.Cursor(wx.CURSOR_SIZING))
        canvas.Bind(wx.EVT_PAINT, self._paint)
        canvas.Bind(wx.EVT_SIZE, lambda e: canvas.Refresh(False))
        for event in (wx.EVT_LEFT_DOWN, wx.EVT_RIGHT_DOWN, wx.EVT_MIDDLE_DOWN):
            canvas.Bind(event, self._press)
        for event in (wx.EVT_LEFT_UP, wx.EVT_RIGHT_UP, wx.EVT_MIDDLE_UP):
            canvas.Bind(event, self._release)
        canvas.Bind(wx.EVT_MOUSE_CAPTURE_LOST, self._lost)
        canvas.Bind(wx.EVT_MOTION, self._move)
        canvas.Bind(wx.EVT_MOUSEWHEEL, self._wheel)
        canvas.Bind(wx.EVT_LEFT_DCLICK, lambda e: self.look(VIEWS[0][1]))

    def _make_canvas(self):
        for samples in (4, 0):                 # smooth edges, if the graphics card has them
            wanted = glcanvas.GLAttributes()
            wanted.PlatformDefaults().MinRGBA(8, 8, 8, 0).DoubleBuffer().Depth(24)
            if samples:
                wanted.SampleBuffers(1).Samplers(samples)
            wanted.EndList()
            if glcanvas.GLCanvas.IsDisplaySupported(wanted):
                return glcanvas.GLCanvas(self, wanted)
        return glcanvas.GLCanvas(self)

    # ------------------------------------------------------------ what is seen
    def set_scene(self, scene: Scene) -> None:
        self.scene = scene
        self.drawn = False
        self.canvas.Refresh(False)

    def look(self, angles: Tuple[float, float]) -> None:
        """Turn to a view, with the whole component in it."""
        self.turn, self.tilt = angles
        self.zoom, self.shift = 1.0, (0.0, 0.0)
        if hasattr(self, "canvas"):
            self.canvas.Refresh(False)

    def set_orthographic(self, on: bool) -> None:
        """Orthographic view, or perspective."""
        self.orthographic = on
        self.canvas.Refresh(False)

    def _press(self, evt):
        self._drag = evt.GetPosition()
        if not self.canvas.HasCapture():
            self.canvas.CaptureMouse()

    def _release(self, _):
        self._drag = None
        if self.canvas.HasCapture():
            self.canvas.ReleaseMouse()

    def _lost(self, _):
        self._drag = None

    def _move(self, evt):
        if self._drag is None:
            return
        moved, self._drag = evt.GetPosition() - self._drag, evt.GetPosition()
        self.drag(moved.x, moved.y, turn=evt.LeftIsDown())

    def drag(self, dx: int, dy: int, turn: bool) -> None:
        size = max(1, min(self.canvas.GetClientSize()))
        if turn:                               # half a turn across the view
            self.turn = (self.turn + dx * 180 / size) % 360
            self.tilt = max(-90.0, min(90.0, self.tilt + dy * 180 / size))
        else:
            self.shift = (self.shift[0] + 2 * dx / size, self.shift[1] - 2 * dy / size)
        self.canvas.Refresh(False)

    def _wheel(self, evt):
        steps = evt.GetWheelRotation() / (evt.GetWheelDelta() or 120)
        size = self.canvas.GetClientSize()
        half = max(1, min(size)) / 2
        self.zoom_at(1.2 ** steps, (evt.GetX() - size.width / 2) / half,
                     (size.height / 2 - evt.GetY()) / half)

    def zoom_at(self, factor: float, x: float, y: float) -> None:
        """What is at ``x``, ``y`` (0, 0: the middle; 1: the edge) stays there."""
        zoom = max(FARTHEST, min(CLOSEST, self.zoom * factor))
        factor, self.zoom = zoom / self.zoom, zoom
        self.shift = (x - (x - self.shift[0]) * factor, y - (y - self.shift[1]) * factor)
        self.canvas.Refresh(False)

    # ------------------------------------------------------------ drawing
    def _paint(self, _):
        wx.PaintDC(self.canvas)                # required, even if nothing is drawn with it
        if self.canvas.IsShownOnScreen() and not self.render():
            wx.CallAfter(self.on_fail)

    def render(self) -> bool:
        """Draw the scene now. False if the graphics card refuses."""
        if self._context is None:
            self._context = glcanvas.GLContext(self.canvas)
        if not self._context.IsOK() or not self.canvas.SetCurrent(self._context):
            return False
        self._draw(_opengl())
        self.canvas.SwapBuffers()
        return True

    def release(self) -> None:
        """Give back what the graphics card holds. To be called before the window is destroyed:
        OpenGL accepts it from the UI thread only, and Python could do it much later, from
        another one, which crashes on Windows."""
        if self._context is not None:
            if self._lists and self.canvas.SetCurrent(self._context):
                for name in self._lists:
                    _opengl().glDeleteLists(name, 1)
            self._context = None
        self._lists = []
        self.scene = None

    def _draw(self, gl) -> None:
        size = self.canvas.GetClientSize() * self.canvas.GetContentScaleFactor()
        width, height = max(1, int(size[0])), max(1, int(size[1]))
        gl.glViewport(0, 0, width, height)
        gl.glClearColor(*(c / 255 for c in Dark.INPUT.Get(False)), 1.0)
        gl.glClear(COLOR_AND_DEPTH)
        if self.scene is None:
            return
        if not self.drawn:
            self._load(gl)
            self.drawn = True
        low, high = self.scene.low, self.scene.high
        radius = max(1e-9, math.dist(low, high) / 2)
        # The eye does not move: the zoom narrows what it sees. So it never enters the model.
        near, far = EYE - 1.5, EYE + 1.5
        half = 1.05 / self.zoom
        if not self.orthographic:                      # what is seen at ``near`` widens behind it
            half *= near / math.sqrt(EYE * EYE - 1)
        x, y = half * width / min(width, height), half * height / min(width, height)
        dx, dy = self.shift[0] * half, self.shift[1] * half
        gl.glMatrixMode(PROJECTION)
        gl.glLoadIdentity()
        (gl.glOrtho if self.orthographic else gl.glFrustum)(
            -x - dx, x - dx, -y - dy, y - dy, near, far)
        gl.glMatrixMode(MODELVIEW)
        gl.glLoadIdentity()
        for light, place, strength in ((LIGHT0, (-0.4, 0.8, 1.0, 0.0), 0.62),
                                       (LIGHT1, (0.8, -0.2, 0.5, 0.0), 0.28)):
            gl.glLightfv(light, POSITION, _floats(*place))       # they follow the user
            gl.glLightfv(light, DIFFUSE, _floats(strength, strength, strength, 1))
            gl.glLightfv(light, SPECULAR, _floats(strength, strength, strength, 1))
            gl.glEnable(light)
        gl.glTranslatef(0, 0, -EYE)
        gl.glRotatef(self.tilt, 1, 0, 0)
        gl.glRotatef(self.turn, 0, 1, 0)
        gl.glScalef(*[1 / radius] * 3)
        gl.glTranslatef(*(-(a + b) / 2 for a, b in zip(low, high)))
        solid, *clear = self._lists
        gl.glCallList(solid)
        gl.glEnable(BLEND)
        gl.glDepthMask(0)
        for name in clear if self.tilt >= 0 else reversed(clear):    # the farthest first
            gl.glCallList(name)
        gl.glDepthMask(1)
        gl.glDisable(BLEND)

    def _load(self, gl) -> None:
        """Give the triangles to the graphics card, once."""
        for name in self._lists:
            gl.glDeleteLists(name, 1)
        gl.glEnable(DEPTH_TEST)
        gl.glEnable(LIGHTING)
        gl.glEnable(NORMALIZE)
        gl.glEnable(COLOR_MATERIAL)            # the colour of a mesh is given by glColor
        gl.glBlendFunc(SRC_ALPHA, ONE_MINUS_SRC_ALPHA)
        gl.glLightModeli(LIGHT_MODEL_TWO_SIDE, 1)
        gl.glLightModelfv(LIGHT_MODEL_AMBIENT, _floats(0.36, 0.36, 0.36, 1))
        gl.glMaterialfv(FRONT_AND_BACK, SPECULAR, _floats(0.25, 0.25, 0.25, 1))
        gl.glMaterialf(FRONT_AND_BACK, SHININESS, 24)
        gl.glEnableClientState(VERTEX_ARRAY)
        gl.glEnableClientState(NORMAL_ARRAY)
        solid = [m for m in self.scene.meshes if m.colour[3] >= 1]
        clear = sorted((m for m in self.scene.meshes if m.colour[3] < 1), key=lambda m: m.height)
        self._lists = []
        for meshes in (solid, *([m] for m in clear)):
            self._lists.append(gl.glGenLists(1))
            gl.glNewList(self._lists[-1], COMPILE)
            for mesh in meshes:
                (gl.glEnable if mesh.one_sided else gl.glDisable)(CULL_FACE)
                gl.glPushMatrix()
                gl.glMultMatrixf(_floats(*mesh.matrix))
                gl.glColor4f(*mesh.colour)
                gl.glVertexPointer(3, FLOAT, 0, mesh.points)
                gl.glNormalPointer(FLOAT, 0, mesh.normals)
                gl.glDrawElements(TRIANGLES, len(mesh.corners) // 4, UNSIGNED_INT, mesh.corners)
                gl.glPopMatrix()
            gl.glEndList()


class ModelDialog(wx.Dialog):
    """Large window with the 3D view, and the drawing from above on request. It opens at once:
    ``show_scene`` or ``show_error`` is called when the 3D model is ready."""

    HELP = "Drag: turn    Right button: move    Wheel: zoom"
    orthographic = False                       # the last choice, for the next window

    def __init__(self, parent, title: str, svg: Optional[bytes], card: wx.Colour):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER
                         | wx.MAXIMIZE_BOX)
        self.message = wx.StaticText(self, label="Preparing the 3D view…",
                                     style=wx.ALIGN_CENTRE_HORIZONTAL)
        self.model = ModelView(self, lambda: self and self.show_error(
            "the graphics card cannot show it"))
        self.model.SetMinSize(self.FromDIP(wx.Size(480, 320)))
        self.flat = SvgView(self, title, size=(480, 320), card=card)
        self.flat.set_svg(svg)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.buttons = {}
        for name, angles in VIEWS:
            self._button(row, name, lambda e, a=angles: self._look(a))
        self.buttons["3D"].SetToolTip("Back to the first view. A double click does it too.")
        self._button(row, "2D drawing", lambda e: self._swap(self.flat))
        self.ortho = wx.CheckBox(self, label="Orthographic")
        self.ortho.SetToolTip("Without perspective: parallel lines stay parallel, and the sizes "
                              "can be compared")
        self.ortho.SetValue(ModelDialog.orthographic)
        self.model.set_orthographic(ModelDialog.orthographic)
        self.ortho.Bind(wx.EVT_CHECKBOX, self._set_ortho)
        row.Add(self.ortho, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
        self.help = wx.StaticText(self, label=self.HELP)
        row.Add(self.help, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
        box = wx.BoxSizer(wx.VERTICAL)
        box.Add(self.message, 1, wx.EXPAND | wx.ALL, 24)
        box.Add(self.model, 1, wx.EXPAND | wx.ALL, 8)
        box.Add(self.flat, 1, wx.EXPAND | wx.ALL, 8)
        box.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.SetSizer(box)
        dress(self)
        self.SetBackgroundColour(Dark.BG)
        self.message.SetForegroundColour(Dark.FG)
        self.help.SetForegroundColour(Dark.MUTED)
        self.ortho.SetForegroundColour(Dark.FG)
        self.SetEscapeId(wx.ID_CANCEL)
        self._swap(self.message)
        self.SetClientSize(self.FromDIP(wx.Size(900, 680)))
        self.CentreOnParent()

    def Destroy(self) -> bool:  # noqa: N802 - wx API
        self.model.release()
        return super().Destroy()

    def _button(self, row: wx.Sizer, name: str, action) -> None:
        button = self.buttons[name] = wx.Button(self, label=name)
        button.SetMinSize((button.GetTextExtent(name).width + self.FromDIP(28), -1))
        button.Bind(wx.EVT_BUTTON, action)
        row.Add(button, 0, wx.RIGHT, 6)

    def _set_ortho(self, evt) -> None:
        ModelDialog.orthographic = evt.IsChecked()
        self.model.set_orthographic(evt.IsChecked())

    def _look(self, angles) -> None:
        self.model.look(angles)
        self._swap(self.model)

    def _swap(self, shown: wx.Window) -> None:
        for win in (self.message, self.model, self.flat):
            win.Show(win is shown)
        self.help.Show(shown is self.model)
        self.ortho.Show(shown is self.model)
        self.update_buttons()
        self.Layout()

    def update_buttons(self) -> None:
        for name, button in self.buttons.items():
            if name == "2D drawing":
                set_enabled(button, bool(self.flat.svg) and not self.flat.IsShown())
            else:
                set_enabled(button, self.model.scene is not None)

    def show_scene(self, scene: Scene) -> None:
        self.model.set_scene(scene)
        self._swap(self.flat if self.flat.IsShown() else self.model)

    def show_error(self, reason: str) -> None:
        self.model.scene = None
        self.message.SetLabel(f"No 3D view: {reason}")
        self._swap(self.flat if self.flat.IsShown() else self.message)
