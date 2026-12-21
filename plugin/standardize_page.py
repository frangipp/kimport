"""Third step of the window: the place is ready, the feature comes later."""

from __future__ import annotations

from typing import Callable

import wx

from theme import Dark
from widgets import LogView


class StandardizePage(wx.Panel):
    def __init__(self, parent, on_next: Callable[[], None]):
        super().__init__(parent)
        v = wx.BoxSizer(wx.VERTICAL)
        v.AddStretchSpacer()
        title = wx.StaticText(self, label="Standardize components")
        title.SetFont(title.GetFont().Bold().Larger().Larger())
        v.Add(title, 0, wx.ALIGN_CENTER | wx.BOTTOM, 10)
        text = wx.StaticText(self, label=(
            "Coming soon: make the imported components follow your conventions (names, "
            "fields, reference prefixes, 3D model placement) before they are written to "
            "the library."), style=wx.ALIGN_CENTER_HORIZONTAL)
        text.Wrap(self.FromDIP(520))
        text.SetForegroundColour(Dark.MUTED)
        v.Add(text, 0, wx.ALIGN_CENTER)
        v.AddStretchSpacer()
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        nxt = wx.Button(self, label="Next: Review  →")
        nxt.Bind(wx.EVT_BUTTON, lambda e: on_next())
        row.Add(nxt, 0)
        v.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.log = LogView(self)
        self.log.SetMinSize(self.FromDIP(wx.Size(-1, 90)))
        v.Add(self.log, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(v)
