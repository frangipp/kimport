"""What is behind a panel shown over a page."""

from __future__ import annotations

from typing import Callable, Optional

import wx

from window.controls.theme import Dark


class Cover(wx.Panel):
    """A dimmed picture of the page, with a panel in the middle. A click beside the panel calls
    ``on_click``, to close it."""

    def __init__(self, parent, on_click: Callable[[], None]):
        super().__init__(parent)
        self.picture: Optional[wx.Bitmap] = None
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: (self.Refresh(), e.Skip()))
        self.Bind(wx.EVT_LEFT_DOWN, lambda e: on_click())
        self.Hide()

    def hold(self, panel: wx.Window) -> None:
        middle = wx.BoxSizer(wx.HORIZONTAL)
        middle.AddStretchSpacer(1)
        middle.Add(panel, 14, wx.EXPAND | wx.TOP | wx.BOTTOM, self.FromDIP(14))
        middle.AddStretchSpacer(1)
        self.SetSizer(middle)

    def take(self, page: wx.Window) -> None:
        """Picture of ``page`` as it is on the screen. Without it, the cover is plain."""
        self.picture = None
        size = page.GetClientSize()
        if not page.IsShownOnScreen() or size.width < 1 or size.height < 1:
            return
        bitmap = wx.Bitmap(size.width, size.height)
        dc = wx.MemoryDC(bitmap)
        if wx.Platform == "__WXGTK__":       # there, wx.ScreenDC always gives its first picture
            dc.Blit(0, 0, size.width, size.height, wx.ClientDC(page), 0, 0)
        else:                                # here, wx.ClientDC leaves out the controls
            origin = page.ClientToScreen((0, 0))
            dc.Blit(0, 0, size.width, size.height, wx.ScreenDC(), origin.x, origin.y)
        dc.SelectObject(wx.NullBitmap)
        self.picture = wx.Bitmap(bitmap.ConvertToImage().AdjustChannels(0.45, 0.45, 0.45))

    def _paint(self, _) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(Dark.INPUT))
        dc.Clear()
        if self.picture is not None:
            dc.DrawBitmap(self.picture, 0, 0)
