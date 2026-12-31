"""What the backups can bring back, shown in the Review step in place of the library.

One row per component that a change took away or replaced, as it was just before that change.
"Restore selected" makes pending imports of them: they are reviewed and applied like the others,
with a choice for each item that the library now holds in another version.

The panel reads the session and calls the window (read_backups, restore).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, List, Optional, Tuple

import wx

from kimport.app.session import Session
from kimport.importing.restore import Saved
from window.controls.sorting import ColumnSort
from window.controls.theme import Dark, set_enabled

if TYPE_CHECKING:
    from window.main_window import MainFrame

READING = "Reading the backups…"
EMPTY = "Nothing to restore: no change has taken away or replaced a component."
HINT = ("Components of {} as they were just before a change. Nothing is written before \"Apply\", "
        "and what was added since then stays.")


class RestorePanel(wx.Panel):
    COLS = (("Component", 210), ("What comes back", 210), ("In the library now", 170),
            ("Date of the change", 140), ("Change", 250))

    def __init__(self, parent, session: Session, window: "MainFrame",
                 on_close: Callable[[], None]):
        super().__init__(parent)
        self.session, self.window = session, window
        self.library = ""                          # the one on display
        self.saved: Optional[List[Saved]] = None   # None while the backups are read
        self.rows: List[Saved] = []
        v = wx.BoxSizer(wx.VERTICAL)
        self.hint = wx.StaticText(self, label="", style=wx.ST_ELLIPSIZE_END)
        self.hint.SetForegroundColour(Dark.MUTED)
        v.Add(self.hint, 0, wx.EXPAND | wx.BOTTOM, 8)
        self.list = wx.ListCtrl(self, style=wx.LC_REPORT)
        for i, (title, width) in enumerate(self.COLS):
            self.list.InsertColumn(i, title, width=self.FromDIP(width))
        self.list.SetMinSize(self.FromDIP(wx.Size(300, 120)))
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: self.update_buttons())
        self.list.Bind(wx.EVT_LIST_ITEM_DESELECTED, lambda e: self.update_buttons())
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self.on_restore())
        self.sorter = ColumnSort(self.list, self.refresh)
        v.Add(self.list, 1, wx.EXPAND)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.restore_btn = wx.Button(self, label="Restore selected")
        self.restore_btn.SetToolTip("Add the selected components to the pending changes")
        self.restore_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_restore())
        self.close_btn = wx.Button(self, label="Back to the review")
        self.close_btn.Bind(wx.EVT_BUTTON, lambda e: on_close())
        row.Add(self.restore_btn, 0)
        row.AddStretchSpacer()
        row.Add(self.close_btn, 0)
        v.Add(row, 0, wx.EXPAND | wx.TOP, 8)
        self.SetSizer(v)

    def open(self) -> None:
        """Read the backups of the active library again."""
        self.library, self.saved = self.session.active_name(), None
        self.refresh()
        self.window.read_backups()

    def received(self, library: str, saved: List[Saved]) -> None:
        if library == self.library:                # another one may have been chosen since
            self.saved = saved
            self.refresh()

    def refresh(self) -> None:
        """What waits in the review already is left out."""
        rows = self.sorter.sort([s for s in self.saved or [] if not self.session.is_restoring(s)],
                                self._texts)
        hint = (READING if self.saved is None else HINT.format(self.library) if rows else EMPTY)
        if hint != self.hint.GetLabel():
            self.hint.SetLabel(hint)
        if rows != self.rows:                  # filled again for nothing, the list would blink
            keep = self.selected()
            self.rows = rows
            self._fill(keep)
        self.update_buttons()

    @staticmethod
    def _texts(s: Saved) -> Tuple[str, ...]:
        return (s.name, s.contents, "another version" if s.replaces else "missing", s.date,
                s.before)

    def _fill(self, keep: List[Saved]) -> None:
        self.list.Freeze()
        try:
            self.list.DeleteAllItems()
            for i, s in enumerate(self.rows):
                for col, text in enumerate(self._texts(s)):
                    if col == 0:
                        self.list.InsertItem(i, text)
                    else:
                        self.list.SetItem(i, col, text)
                if s in keep:
                    self.list.Select(i)
        finally:
            self.list.Thaw()

    def selected(self) -> List[Saved]:
        return [s for i, s in enumerate(self.rows) if self.list.IsSelected(i)]

    def update_buttons(self) -> None:
        set_enabled(self.restore_btn, self.list.GetSelectedItemCount() > 0)

    def on_restore(self) -> None:
        if self.restore_btn.IsEnabled():
            self.window.restore(self.selected())
