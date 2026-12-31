"""The small animated sign that tells that kimport is working: searching, analysing,
preparing, drawing or writing.

``Spinner`` is the turning ring alone: ``start``/``stop`` it from anywhere, for example next
to a search field. ``ActivityIndicator`` is a spinner and a short text that follow, by
themselves, a list of tasks given by a function (``watch``): the window gives the labels of
the tasks of its workers. Both keep their size when idle, so nothing moves around them."""

from __future__ import annotations

import math
from typing import Callable, List, Optional

import wx

from window.controls.theme import Dark

STEP_MS = 80          # one frame of the animation
POLL_MS = 150         # how often the indicator reads the tasks
DOTS = 8


class Spinner(wx.Panel):
    """A ring of dots, one of them bright, turning while ``running``. Draws nothing when
    stopped."""

    def __init__(self, parent, size: int = 18):
        super().__init__(parent)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        side = self.FromDIP(size)
        self.SetMinSize((side, side))
        self.frame = 0
        self.running = False
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._tick, self.timer)
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._destroyed)

    def start(self) -> None:
        if not self.running:
            self.running = True
            self.timer.Start(STEP_MS)
            self.Refresh()

    def stop(self) -> None:
        if self.running:
            self.running = False
            self.timer.Stop()
            self.Refresh()

    def _destroyed(self, evt) -> None:
        if evt.GetEventObject() is self:
            self.timer.Stop()
        evt.Skip()

    def _tick(self, _) -> None:
        self.frame = (self.frame + 1) % DOTS
        self.Refresh()

    def _paint(self, _) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(self.GetParent().GetBackgroundColour()))
        dc.Clear()
        if not self.running:
            return
        gc = wx.GraphicsContext.Create(dc)
        w, h = self.GetClientSize()
        side = min(w, h)
        cx, cy = w / 2, h / 2
        dot = max(2.0, side / 5.5)
        radius = side / 2 - dot
        gc.SetPen(wx.TRANSPARENT_PEN)
        for i in range(DOTS):
            age = (self.frame - i) % DOTS              # 0: the bright one, then fading
            strength = 1.0 - age / DOTS
            colour = Dark.ACCENT if age == 0 else Dark.FG
            gc.SetBrush(wx.Brush(wx.Colour(colour.Red(), colour.Green(), colour.Blue(),
                                           int(40 + 215 * strength ** 2))))
            angle = 2 * math.pi * i / DOTS - math.pi / 2
            x, y = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
            gc.DrawEllipse(x - dot / 2, y - dot / 2, dot, dot)


def describe(labels: List[str]) -> str:
    """Short text for the tasks: the oldest one, and how many others."""
    if not labels:
        return ""
    text = labels[0]
    return f"{text}  (+{len(labels) - 1})" if len(labels) > 1 else text


class ActivityIndicator(wx.Panel):
    """Spinner and text, shown while ``tasks()`` gives at least one label. The tooltip lists
    them all."""

    def __init__(self, parent, width: int = 250):
        super().__init__(parent)
        self.tasks: Optional[Callable[[], List[str]]] = None
        self.labels: List[str] = []
        self.spinner = Spinner(self)
        self.text = wx.StaticText(self, label="", style=wx.ST_ELLIPSIZE_MIDDLE | wx.ST_NO_AUTORESIZE)
        self.text.SetForegroundColour(Dark.MUTED)
        sizer = wx.BoxSizer(wx.HORIZONTAL)
        sizer.Add(self.spinner, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        sizer.Add(self.text, 1, wx.ALIGN_CENTER_VERTICAL)
        self.SetSizer(sizer)
        self.SetMinSize((self.FromDIP(width), -1))
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda e: self.update(), self.timer)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._destroyed)

    def watch(self, tasks: Callable[[], List[str]]) -> None:
        """Follow the labels given by ``tasks`` from now on."""
        self.tasks = tasks
        self.timer.Start(POLL_MS)
        self.update()

    def update(self) -> None:
        labels = self.tasks() if self.tasks else []
        if labels == self.labels:
            return
        self.labels = labels
        if labels:
            self.spinner.start()
        else:
            self.spinner.stop()
        self.text.SetLabel(describe(labels))
        self.SetToolTip("\n".join(labels))
        self.spinner.SetToolTip("\n".join(labels))
        self.text.SetToolTip("\n".join(labels))

    def _destroyed(self, evt) -> None:
        if evt.GetEventObject() is self:
            self.timer.Stop()
        evt.Skip()
