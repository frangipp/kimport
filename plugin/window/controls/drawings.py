"""Controls and icons drawn by hand: step band, drop zone, preview, tree icons."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional, Tuple

import wx

from window.controls.theme import ICONS, Dark


class StepBar(wx.Panel):
    """The band at the top of the window: the steps of the tool, in order, drawn
    as arrows. Every step can be clicked; ``on_select(index)`` is called."""

    def __init__(self, parent, steps, on_select: Callable[[int], None]):
        super().__init__(parent, style=wx.WANTS_CHARS)
        self.steps = list(steps)
        self.badges = [""] * len(self.steps)
        self.muted = [False] * len(self.steps)
        self.current = 0
        self.hover = -1
        self.on_select = on_select
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetMinSize((-1, self.FromDIP(38)))
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: self.Refresh())
        self.Bind(wx.EVT_MOTION, self._motion)
        self.Bind(wx.EVT_LEAVE_WINDOW, lambda e: self._set_hover(-1))
        self.Bind(wx.EVT_LEFT_DOWN, self._click)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))

    def select(self, i: int) -> None:
        self.current = i
        self.Refresh()

    def set_badge(self, i: int, text: str) -> None:
        if self.badges[i] != text:
            self.badges[i] = text
            self.Refresh()

    def _rects(self):
        w, h = self.GetClientSize()
        n = len(self.steps)
        step = w / n
        return [(int(i * step), 0, int((i + 1) * step) - int(i * step), h) for i in range(n)]

    def _hit(self, x: int) -> int:
        for i, (rx, _, rw, _) in enumerate(self._rects()):
            if rx <= x < rx + rw:
                return i
        return -1

    def _set_hover(self, i: int) -> None:
        if i != self.hover:
            self.hover = i
            self.Refresh()

    def _motion(self, evt):
        self._set_hover(self._hit(evt.GetX()))

    def _click(self, evt):
        i = self._hit(evt.GetX())
        if i >= 0:
            self.on_select(i)

    def _paint(self, _):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(self.GetParent().GetBackgroundColour()))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        tip = self.FromDIP(12)
        font = self.GetFont()
        bold = font.Bold()
        for i, (x, y, w, h) in enumerate(self._rects()):
            colour = Dark.ACCENT if i == self.current else (
                Dark.STEP_HOVER if i == self.hover else Dark.STEP)
            path = gc.CreatePath()
            left_notch = tip if i > 0 else 0
            right_tip = tip if i < len(self.steps) - 1 else 0
            gap = self.FromDIP(3)
            path.MoveToPoint(x, y)
            path.AddLineToPoint(x + w - right_tip - gap, y)
            path.AddLineToPoint(x + w - gap, y + h / 2)
            path.AddLineToPoint(x + w - right_tip - gap, y + h)
            path.AddLineToPoint(x, y + h)
            path.AddLineToPoint(x + left_notch, y + h / 2)
            path.CloseSubpath()
            gc.SetBrush(wx.Brush(colour))
            gc.SetPen(wx.TRANSPARENT_PEN)
            gc.FillPath(path)
            text = f"{i + 1}  {self.steps[i]}"
            fg = Dark.MUTED if self.muted[i] and i != self.current else Dark.FG
            gc.SetFont(bold if i == self.current else font, fg)
            tw, th = gc.GetTextExtent(text)[:2]
            badge = self.badges[i]
            bw = 0
            if badge:
                badge_w = gc.GetTextExtent(badge)[0]
                bw = max(badge_w + self.FromDIP(12), th + self.FromDIP(8))     # a disc at least
            tx = x + left_notch + (w - left_notch - right_tip - gap - tw - bw) / 2
            gc.DrawText(text, tx, y + (h - th) / 2)
            if badge:
                bx, bh = tx + tw + self.FromDIP(8), th + self.FromDIP(4)
                warn = badge.startswith("⚠")
                gc.SetBrush(wx.Brush(Dark.WARN if warn else wx.Colour(235, 235, 240)))
                gc.DrawRoundedRectangle(bx, y + (h - bh) / 2, bw - self.FromDIP(4), bh, bh / 2)
                gc.SetFont(font, wx.Colour(30, 30, 32))
                gc.DrawText(badge, bx + (bw - self.FromDIP(4) - badge_w) / 2, y + (h - th) / 2)


class DropZone(wx.Panel):
    """Dashed area that receives dropped files and opens a file dialog when
    clicked. ``on_files(paths)`` receives the chosen paths."""

    TEXT = ("Drop .zip archives or component folders here, or click to choose archives")

    def __init__(self, parent, on_files: Callable[[list], None]):
        super().__init__(parent)
        self.on_files = on_files
        self.hover = False
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetMinSize((-1, self.FromDIP(54)))
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self.SetToolTip("Click to choose .zip archives, or drag archives and folders "
                        "from the file explorer")
        self.SetDropTarget(PathDrop(on_files))
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: self.Refresh())
        self.Bind(wx.EVT_ENTER_WINDOW, lambda e: self._set_hover(True))
        self.Bind(wx.EVT_LEAVE_WINDOW, lambda e: self._set_hover(False))
        self.Bind(wx.EVT_LEFT_UP, self._browse)

    def _set_hover(self, on: bool) -> None:
        self.hover = on
        self.Refresh()

    def _browse(self, _):
        with wx.FileDialog(self, "Choose archives", wildcard="Zip archives (*.zip)|*.zip",
                           style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.on_files([Path(p) for p in dlg.GetPaths()])

    def _paint(self, _):
        dc = wx.AutoBufferedPaintDC(self)
        bg = self.GetParent().GetBackgroundColour()
        dc.SetBackground(wx.Brush(bg))
        dc.Clear()
        w, h = self.GetClientSize()
        m = self.FromDIP(2)
        colour = Dark.ACCENT if self.hover else Dark.MUTED
        fill = wx.Colour(40, 52, 68) if self.hover else Dark.INPUT
        dc.SetBrush(wx.Brush(fill))
        dc.SetPen(wx.Pen(colour, self.FromDIP(1), wx.PENSTYLE_SHORT_DASH))
        dc.DrawRoundedRectangle(m, m, w - 2 * m, h - 2 * m, self.FromDIP(6))
        dc.SetTextForeground(Dark.FG if self.hover else Dark.MUTED)
        dc.SetFont(self.GetFont())
        text = "⇩  " + self.TEXT
        tw, th = dc.GetTextExtent(text)
        dc.DrawText(text, max(m * 4, (w - tw) // 2), (h - th) // 2)


class PathDrop(wx.FileDropTarget):
    def __init__(self, on_files: Callable[[list], None]):
        super().__init__()
        self.on_files = on_files

    def OnDropFiles(self, x, y, filenames):  # noqa: N802 - wx API
        self.on_files([Path(f) for f in filenames])
        return True


def svg_size(data: bytes) -> Tuple[float, float]:
    """Width and height written in the header of an SVG file (0, 0 if absent)."""
    found = [re.search(rb'<svg[^>]*?\s%s="([0-9.]+)' % key, data) for key in (b"width", b"height")]
    return tuple(float(m.group(1)) if m else 0.0 for m in found)


class SvgView(wx.Panel):
    """Small drawing (SVG) on a light card, with a caption under it."""

    def __init__(self, parent, caption: str, size=(170, 120), card=wx.Colour(236, 236, 232)):
        super().__init__(parent)
        self.caption = caption
        self.card = card
        self.svg: Optional[bytes] = None
        self._bitmap: Optional[wx.Bitmap] = None           # the drawing, at the size shown
        self._fit = (0, 0)
        self.message = ""
        self.on_click: Optional[Callable[[], None]] = None     # instead of a large drawing
        self.request: object = None      # last drawing asked for, see MainFrame._draw
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetMinSize(self.FromDIP(wx.Size(*size)))
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: self.Refresh())
        self.Bind(wx.EVT_LEFT_UP, lambda e: self.open())

    def open(self) -> None:
        """A click shows the drawing in a large window, or does ``on_click``."""
        if self.on_click is not None:
            self.on_click()
            return
        if not self.svg or isinstance(self.GetParent(), wx.Dialog):
            return
        with wx.Dialog(self, title=self.caption,
                       style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER) as dlg:
            dlg.SetBackgroundColour(Dark.BG)
            view = SvgView(dlg, self.caption, size=(900, 640), card=self.card)
            view.set_svg(self.svg)
            box = wx.BoxSizer(wx.VERTICAL)
            box.Add(view, 1, wx.EXPAND | wx.ALL, 8)
            dlg.SetSizerAndFit(box)
            dlg.CentreOnParent()
            dlg.SetEscapeId(wx.ID_CANCEL)
            dlg.ShowModal()

    def set_svg(self, data: Optional[bytes], message: str = "", reason: str = "") -> None:
        """Show a drawing, or ``message`` if there is none (``reason``: in the tooltip)."""
        if data is not None and data == self.svg:
            self._show_click(reason)
            return
        self._bitmap = None
        self.svg = data if data and self._render(data, 16, 16, 1) else None
        if data and not self.svg:
            message = message or "cannot display the drawing"
        self.message = message
        self._show_click(reason)
        self.Refresh()

    def _show_click(self, reason: str) -> None:
        """Tell what a click does, if it does something."""
        self.SetToolTip("Click to see it in 3D" if self.on_click else
                        "Click to enlarge" if self.svg else reason[:500])
        self.SetCursor(wx.Cursor(wx.CURSOR_MAGNIFIER) if self.svg or self.on_click
                       else wx.NullCursor)

    @staticmethod
    def _render(data: bytes, max_w: int, max_h: int, density: float) -> Optional[wx.Bitmap]:
        """The drawing, as large as fits. ``density``: pixels of the screen for one of the
        window (1 on Windows, 2 on some screens elsewhere). Not with ``wx.svg``: KiCad ships
        wxPython without the compiled part of that module."""
        w, h = svg_size(data)
        if w <= 0 or h <= 0 or max_w <= 0 or max_h <= 0:
            return None
        scale = min(max_w / w, max_h / h) * density
        size = wx.Size(max(1, round(w * scale)), max(1, round(h * scale)))
        bundle = wx.BitmapBundle.FromSVG(data, size)
        if not bundle.IsOk():
            return None
        bitmap = bundle.GetBitmap(size)
        bitmap.SetScaleFactor(density)
        return bitmap

    def _fitted(self, max_w: int, max_h: int) -> Optional[wx.Bitmap]:
        """The drawing at the size of the panel, made again only when that size changes."""
        if self._bitmap is None or self._fit != (max_w, max_h):
            self._bitmap = (self._render(self.svg, max_w, max_h, self.GetContentScaleFactor())
                            if self.svg else None)
            self._fit = (max_w, max_h)
        return self._bitmap

    def _paint(self, _):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(self.GetParent().GetBackgroundColour()))
        dc.Clear()
        w, h = self.GetClientSize()
        cap_h = dc.GetTextExtent("Ag")[1] + self.FromDIP(4)
        card_h = h - cap_h
        dc.SetPen(wx.Pen(Dark.STEP))
        dc.SetBrush(wx.Brush(self.card if self.svg else Dark.INPUT))
        dc.DrawRoundedRectangle(0, 0, w, card_h, self.FromDIP(4))
        pad = self.FromDIP(8)
        bmp = self._fitted(w - 2 * pad, card_h - 2 * pad)
        if bmp:
            size = bmp.GetLogicalSize()
            dc.DrawBitmap(bmp, int(w - size[0]) // 2, int(card_h - size[1]) // 2, True)
        elif self.message:
            dc.SetTextForeground(Dark.MUTED)
            dc.SetFont(self.GetFont().Smaller())
            tw, th = dc.GetTextExtent(self.message)
            dc.DrawText(self.message, max(2, (w - tw) // 2), (card_h - th) // 2)
        dc.SetTextForeground(Dark.MUTED)
        dc.SetFont(self.GetFont().Smaller())
        tw, _ = dc.GetTextExtent(self.caption)
        dc.DrawText(self.caption, (w - tw) // 2, card_h + self.FromDIP(2))


def tree_icons(win: wx.Window) -> wx.ImageList:
    """Small glyphs of the review tree, in this order: component imported with
    kimport, component added outside kimport, staged import, symbol, footprint,
    3D model."""
    def kimport_logo(gc, s):
        icon = ICONS / "kimport-24.png"
        if icon.is_file():
            img = wx.Image(str(icon), wx.BITMAP_TYPE_PNG).Scale(s, s, wx.IMAGE_QUALITY_HIGH)
            gc.DrawBitmap(wx.Bitmap(img), 0, 0, s, s)
        else:
            gc.SetBrush(wx.Brush(Dark.ACCENT))
            gc.DrawEllipse(2, 2, s - 4, s - 4)

    def manual(gc, s):  # discreet hollow circle
        gc.SetPen(wx.Pen(Dark.MUTED, max(1, s // 10)))
        gc.SetBrush(wx.TRANSPARENT_BRUSH)
        gc.DrawEllipse(s * 0.25, s * 0.25, s * 0.5, s * 0.5)

    def staged(gc, s):  # plus in a blue disc
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.SetBrush(wx.Brush(Dark.ACCENT))
        gc.DrawEllipse(1, 1, s - 2, s - 2)
        gc.SetPen(wx.Pen(wx.WHITE, max(2, s // 8)))
        gc.StrokeLine(s / 2, s * 0.27, s / 2, s * 0.73)
        gc.StrokeLine(s * 0.27, s / 2, s * 0.73, s / 2)

    def symbol(gc, s):  # amplifier triangle with two pins
        gc.SetPen(wx.Pen(wx.Colour(200, 120, 110), max(1, s // 12)))
        gc.SetBrush(wx.Brush(wx.Colour(250, 240, 200)))
        p = gc.CreatePath()
        p.MoveToPoint(s * 0.3, s * 0.15)
        p.AddLineToPoint(s * 0.85, s * 0.5)
        p.AddLineToPoint(s * 0.3, s * 0.85)
        p.CloseSubpath()
        gc.DrawPath(p)
        gc.StrokeLine(s * 0.05, s * 0.35, s * 0.3, s * 0.35)
        gc.StrokeLine(s * 0.05, s * 0.65, s * 0.3, s * 0.65)

    def footprint(gc, s):  # outline with four pads
        gc.SetPen(wx.Pen(wx.Colour(220, 220, 120), max(1, s // 14)))
        gc.SetBrush(wx.TRANSPARENT_BRUSH)
        gc.DrawRectangle(s * 0.22, s * 0.22, s * 0.56, s * 0.56)
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.SetBrush(wx.Brush(wx.Colour(200, 60, 60)))
        for x in (0.05, 0.75):
            for y in (0.25, 0.6):
                gc.DrawRectangle(s * x, s * y, s * 0.2, s * 0.15)

    def model(gc, s):  # cube
        gc.SetPen(wx.Pen(wx.Colour(120, 170, 220), max(1, s // 14)))
        top = gc.CreatePath()
        top.MoveToPoint(s * 0.5, s * 0.1)
        top.AddLineToPoint(s * 0.9, s * 0.3)
        top.AddLineToPoint(s * 0.5, s * 0.5)
        top.AddLineToPoint(s * 0.1, s * 0.3)
        top.CloseSubpath()
        gc.SetBrush(wx.Brush(wx.Colour(150, 195, 235)))
        gc.DrawPath(top)
        for pts, colour in ((((0.1, 0.3), (0.5, 0.5), (0.5, 0.9), (0.1, 0.7)), (90, 140, 200)),
                            (((0.9, 0.3), (0.5, 0.5), (0.5, 0.9), (0.9, 0.7)), (60, 105, 165))):
            side = gc.CreatePath()
            side.MoveToPoint(s * pts[0][0], s * pts[0][1])
            for x, y in pts[1:]:
                side.AddLineToPoint(s * x, s * y)
            side.CloseSubpath()
            gc.SetBrush(wx.Brush(wx.Colour(*colour)))
            gc.DrawPath(side)

    return _image_list(win.FromDIP(16), (kimport_logo, manual, staged, symbol, footprint, model))


def _image_list(size: int, paints) -> wx.ImageList:
    images = wx.ImageList(size, size)
    for paint in paints:
        bmp = wx.Bitmap(size, size, 32)
        bmp.UseAlpha()
        dc = wx.MemoryDC(bmp)
        dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0)))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        paint(gc, size)
        del gc
        dc.SelectObject(wx.NullBitmap)
        images.Add(bmp)
    return images


# Pictures of ``row_icons``, in their order.
ADD, ADD_OFF, ADDED, OPEN, OPEN_OFF = range(5)


def row_icons(win: wx.Window) -> wx.ImageList:
    """Small buttons of a row: add (possible, impossible, done), open the source."""
    def button(gc, s, on: bool) -> None:
        """Frame of the button, and the pen of what is drawn in it."""
        gc.SetPen(wx.Pen(Dark.MUTED if on else Dark.STEP, 1))
        gc.SetBrush(wx.Brush(Dark.STEP if on else Dark.INPUT))
        gc.DrawRoundedRectangle(0.5, 0.5, s - 2, s - 2, s * 0.2)
        gc.SetPen(wx.Pen(Dark.FG if on else Dark.DISABLED, max(1, s // 10)))

    def add(gc, s, on=True):
        button(gc, s, on)
        gc.StrokeLine(s * 0.48, s * 0.25, s * 0.48, s * 0.71)
        gc.StrokeLine(s * 0.25, s * 0.48, s * 0.71, s * 0.48)

    def added(gc, s):  # tick, without a frame: nothing to click
        gc.SetPen(wx.Pen(Dark.OK, max(2, s // 8)))
        gc.StrokeLines([(s * 0.2, s * 0.5), (s * 0.42, s * 0.72), (s * 0.8, s * 0.25)])

    def leave(gc, s, on=True):  # arrow to the top right
        button(gc, s, on)
        gc.StrokeLine(s * 0.28, s * 0.68, s * 0.68, s * 0.28)
        gc.StrokeLines([(s * 0.38, s * 0.28), (s * 0.68, s * 0.28), (s * 0.68, s * 0.58)])

    return _image_list(win.FromDIP(18), (
        add, lambda gc, s: add(gc, s, False), added, leave, lambda gc, s: leave(gc, s, False)))
