"""List whose first columns hold small buttons, one of each per row.

A wx.ListCtrl cannot hold real buttons: they are pictures, and the list finds which one is under
the mouse. The page gives the picture of each cell, and is called when one is clicked."""

from __future__ import annotations

from typing import Callable, Sequence, Tuple

import wx

from window.controls.drawings import row_icons


class ButtonList(wx.ListCtrl):
    def __init__(self, parent, buttons: int, columns: Sequence[Tuple[str, int]],
                 on_button: Callable[[int, int], None], tip: Callable[[int, int], str]):
        """``buttons``: how many columns of buttons, before the ``columns`` (title, width).
        ``on_button(row, i)`` and ``tip(row, i)``: about the i-th button of a row."""
        super().__init__(parent, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self.buttons, self.on_button, self.tip = buttons, on_button, tip
        self.icons = row_icons(self)
        self.SetImageList(self.icons, wx.IMAGE_LIST_SMALL)
        for i in range(buttons):
            self.InsertColumn(i, "", width=self.icons.GetSize(0)[0] + self.FromDIP(12))
        for i, (title, width) in enumerate(columns, buttons):
            self.InsertColumn(i, title, width=self.FromDIP(width))
        # On Linux the rows are a window inside the list.
        self.rows = self.GetMainWindow() if hasattr(self, "GetMainWindow") else self
        self.rows.Bind(wx.EVT_LEFT_DOWN, self._click)
        self.rows.Bind(wx.EVT_LEFT_DCLICK, self._click)
        self.rows.Bind(wx.EVT_MOTION, self._motion)

    def add_row(self, icons: Sequence[int], texts: Sequence[str]) -> int:
        row = self.InsertItem(self.GetItemCount(), "", icons[0])
        for i, icon in enumerate(icons[1:], 1):
            self.SetItem(row, i, "", icon)
        for i, text in enumerate(texts, self.buttons):
            self.SetItem(row, i, text)
        return row

    def button_at(self, position: wx.Point) -> Tuple[int, int]:
        """Row and button under the mouse, or (-1, -1)."""
        x = position.x - (self.GetItemRect(0).x if self.GetItemCount() else 0)    # scrolled
        for i in range(self.buttons):
            width = self.GetColumnWidth(i)
            if 0 <= x < width:
                for row in range(self.GetTopItem(), self.GetItemCount()):
                    rect = self._row_rect(row)
                    if rect.top <= position.y <= rect.bottom:
                        return row, i
                    if rect.top > position.y:
                        break
                break
            x -= width
        return -1, -1

    def _row_rect(self, row: int) -> wx.Rect:
        """In the coordinates of the mouse events."""
        rect = self.GetItemRect(row)
        if self.rows is not self:                  # the list counts its header, not the rows
            rect.y += self.ClientToScreen((0, 0)).y - self.rows.ClientToScreen((0, 0)).y
        return rect

    def _click(self, evt) -> None:
        row, button = self.button_at(evt.GetPosition())
        if row < 0:
            evt.Skip()
        elif evt.LeftDown():                       # a double click is not a second click
            self.on_button(row, button)

    def _motion(self, evt) -> None:
        evt.Skip()
        row, button = self.button_at(evt.GetPosition())
        tip = self.tip(row, button) if row >= 0 else ""
        self.rows.SetCursor(wx.Cursor(wx.CURSOR_HAND) if tip else wx.NullCursor)
        if tip != (self.rows.GetToolTipText() or ""):
            self.rows.SetToolTip(tip)
