"""The versions of the active library, shown in the Review step in place of its content.

At the top, one row per version, the last one first; before them, what was changed outside
kimport and is in no version yet. Under it, what the selected version changed, with a drawing
before and after. A change can be undone, whole or in part, and the library can go back to any
version: both only make pending changes, reviewed and applied like the others.

The panel reads the session and calls the window (read_history, undo, go_back, forget_versions,
draw_version).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, List, Optional, Sequence, Set, Tuple

import wx

from kimport.app.session import History, Session
from kimport.importing import restore
from kimport.libraries.versions import MODEL, Difference, Key, Version
from window.controls.drawings import SvgView
from window.controls.sorting import ColumnSort
from window.controls.theme import Dark, set_enabled

if TYPE_CHECKING:
    from window.main_window import MainFrame

READING = "Reading the history…"
UNREADABLE = "The history cannot be read."
KIND_LABEL = {"symbol": "Symbol", "footprint": "Footprint", "model": "3D model"}
STATE_LABEL = {restore.AFTER: "as after this change", restore.BEFORE: "as before this change",
               restore.MISSING: "missing", restore.CHANGED: "changed again since"}
VERSION_COLS = (("Version", 90), ("Date", 150), ("Change", 420), ("Items", 260))
CHANGE_COLS = (("Item", 230), ("Kind", 90), ("Change", 90), ("In the library now", 170))
SYMBOL_CARD, FOOTPRINT_CARD = wx.Colour(236, 236, 232), wx.Colour(0, 0, 0)    # like in KiCad


def change_of(d: Difference) -> str:
    return "added" if d.before is None else "removed" if d.after is None else "changed"


def contents(v: Version) -> str:
    """"2 added, 1 removed"."""
    if v.before is None:
        return f"{len(v.tree)} in the library"
    changes = [change_of(d) for d in v.changes]
    return ", ".join(f"{changes.count(c)} {c}" for c in ("added", "changed", "removed")
                     if c in changes)


def readable_size(size: int) -> str:
    return f"{size / 1e6:.1f} MB" if size >= 1e5 else f"{max(1, round(size / 1e3))} kB"


class HistoryPanel(wx.Panel):
    def __init__(self, parent, session: Session, window: "MainFrame",
                 on_close: Callable[[], None]):
        super().__init__(parent)
        self.session, self.window = session, window
        self.library = ""                          # the one on display
        self.history: Optional[History] = None
        self.state = READING                       # shown while there is no history
        self.versions: List[Version] = []          # rows of the first list
        self.changes: List[Difference] = []        # rows of the second one
        self.version: Optional[Version] = None     # the selected one
        self.drawn: Optional[Tuple] = None
        self.filling = False
        self.waiting: List[Callable[[], None]] = []

        v = wx.BoxSizer(wx.VERTICAL)
        self.hint = wx.StaticText(self, label="", style=wx.ST_ELLIPSIZE_END)
        self.hint.SetForegroundColour(Dark.MUTED)
        v.Add(self.hint, 0, wx.EXPAND | wx.BOTTOM, 8)
        self.version_list = self._list(VERSION_COLS, wx.LC_SINGLE_SEL, self.on_version)
        self.version_sort = ColumnSort(self.version_list, self.refresh)
        v.Add(self.version_list, 3, wx.EXPAND)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.change_list = self._list(CHANGE_COLS, 0, self.on_change)
        self.change_sort = ColumnSort(self.change_list, self._show_changes)
        row.Add(self.change_list, 1, wx.EXPAND)
        self.views = [SvgView(self, label, size=(180, 130)) for label in ("Before", "After")]
        for view in self.views:
            row.Add(view, 0, wx.EXPAND | wx.LEFT, 8)
        v.Add(row, 2, wx.EXPAND | wx.TOP, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.undo_btn = wx.Button(self, label="Undo selected items")     # the longest label
        self.undo_btn.SetMinSize(self.undo_btn.GetBestSize())
        self.undo_btn.SetToolTip("Put back what this version changed, and keep the later changes. "
                                 "To undo only a part of it, select its items in the list.")
        self.undo_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_undo())
        self.back_btn = wx.Button(self, label="Go back to this version")
        self.back_btn.SetToolTip("Make the whole library as it was in this version. The later "
                                 "versions stay in the history.")
        self.back_btn.Bind(wx.EVT_BUTTON, lambda e: self.window.go_back(self.version))
        self.forget_btn = wx.Button(self, label="Delete older versions…")
        self.forget_btn.SetToolTip("Make room on the disk: forget what comes before the selected "
                                   "version")
        self.forget_btn.Bind(wx.EVT_BUTTON, lambda e: self.window.forget_versions(self.version))
        self.close_btn = wx.Button(self, label="Back to the review")
        self.close_btn.Bind(wx.EVT_BUTTON, lambda e: on_close())
        for b in (self.undo_btn, self.back_btn, self.forget_btn):
            row.Add(b, 0, wx.RIGHT, 6)
        row.AddStretchSpacer()
        row.Add(self.close_btn, 0)
        v.Add(row, 0, wx.EXPAND | wx.TOP, 8)
        self.SetSizer(v)

    def _list(self, columns, style: int, on_select: Callable[[], None]) -> wx.ListCtrl:
        out = wx.ListCtrl(self, style=wx.LC_REPORT | style)
        for i, (title, width) in enumerate(columns):
            out.InsertColumn(i, title, width=self.FromDIP(width))
        out.SetMinSize(self.FromDIP(wx.Size(300, 100)))
        for event in (wx.EVT_LIST_ITEM_SELECTED, wx.EVT_LIST_ITEM_DESELECTED):
            out.Bind(event, lambda e: self._selection_changed(on_select))
        return out

    def _selection_changed(self, then: Callable[[], None]) -> None:
        """Another row is one event for the old one, one for the new one, and a range is one for
        each row: look at the lists once, after them all."""
        if self.filling or then in self.waiting:
            return
        self.waiting.append(then)

        def look() -> None:
            if self:                               # not destroyed meanwhile
                self.waiting.remove(then)
                then()

        wx.CallAfter(look)

    # ================================================================ content
    def open(self) -> None:
        """Read the history of the active library again."""
        self.library, self.history = self.session.active_name(), None
        self.state, self.version = READING, None
        self.refresh()
        self.window.read_history()

    def received(self, library: str, history: Optional[History]) -> None:
        if library == self.library:                # another one may have been chosen since
            if self.waiting:                       # a click not followed yet: not lost
                self.on_version()
            self.history, self.state = history, UNREADABLE
            if history is not None:                # the same row, if it is read again
                rows = [*([history.current] if history.current else []), *history.versions[::-1]]
                self.version = next((v for v in rows if self.version is not None
                                     and v.number == self.version.number), rows[0])
            self.refresh()

    def is_old(self, outside: Optional[Version]) -> bool:
        """The library changed since the history was read. ``outside``: its changes that are in no
        version."""
        h = self.history
        return h is not None and h.now != (outside or h.versions[-1]).tree

    def refresh(self) -> None:
        h = self.history
        versions = [] if h is None else ([h.current] if h.current else []) + h.versions[::-1]
        versions = self.version_sort.sort(versions, self._version_texts)
        hint = self.state
        if h is not None:
            count = len(h.versions)
            hint = (f"{count} version{'s' if count > 1 else ''} of {self.library}, "
                    f"{readable_size(h.size)} on the disk. Nothing is written before \"Apply\".")
        if hint != self.hint.GetLabel():
            self.hint.SetLabel(hint)
        if versions != self.versions:              # filled again for nothing, it would blink
            self.versions = versions
            self._fill(self.version_list, [self._version_texts(v) for v in versions],
                       [i for i, v in enumerate(versions) if v is self.version])
        self._show_changes()

    @staticmethod
    def _version_texts(v: Version) -> Tuple[str, ...]:
        return (str(v.number) if v.number else "not kept yet", v.date.replace("T", " "), v.text,
                contents(v))

    def _change_texts(self, d: Difference) -> Tuple[str, ...]:
        return d.name, KIND_LABEL[d.kind], change_of(d), STATE_LABEL[
            restore.state(d, self.history.now)]

    def _show_changes(self) -> None:
        """What the selected version changed."""
        changes = self.change_sort.sort(self.version.changes if self.version else [],
                                        self._change_texts)
        if changes != self.changes:
            keep = self.selected()
            self.changes = changes
            self._fill(self.change_list, [self._change_texts(d) for d in changes],
                       [i for i, d in enumerate(changes) if d in keep])
        self.update_buttons()
        self._draw()

    def _fill(self, target: wx.ListCtrl, rows: Sequence[Tuple[str, ...]], selected: List[int]
              ) -> None:
        self.filling = True
        target.Freeze()
        try:
            target.DeleteAllItems()
            for i, texts in enumerate(rows):
                target.InsertItem(i, texts[0])
                for col, text in enumerate(texts[1:], 1):
                    target.SetItem(i, col, text)
            for i in selected:
                target.Select(i)
        finally:
            target.Thaw()
            self.filling = False

    def _draw(self) -> None:
        """The first selected item, before and after. If there is none, the first item."""
        d = next(iter(self.selected() or [d for d in self.changes if d.kind != MODEL]), None)
        wanted = (self.version, d)
        if wanted == self.drawn:
            return
        self.drawn = wanted
        for view, tree, content in zip(
                self.views, (self.version.before, self.version.tree) if d else (None, None),
                (d.before, d.after) if d else (None, None)):
            view.request = None                    # a drawing asked before is not wanted
            view.card = FOOTPRINT_CARD if d and d.kind == "footprint" else SYMBOL_CARD
            if content is None or d.kind == MODEL:
                view.set_svg(None, "" if d is None else "no preview" if content else "not there")
            else:
                self.window.draw_version(tree, d.kind, d.name, view)

    # ================================================================ selection
    def selected(self) -> List[Difference]:
        return [d for i, d in enumerate(self.changes) if self.change_list.IsSelected(i)]

    def on_version(self) -> None:
        i = self.version_list.GetFirstSelected()
        version = self.versions[i] if i >= 0 else None
        if version is not self.version:
            self.version = version
            self._show_changes()

    def on_change(self) -> None:
        self.update_buttons()
        self._draw()

    def _to_undo(self) -> Tuple[List[Difference], bool]:
        """The changes to undo, and if they are only a part of the version."""
        chosen = self.selected()
        part = 0 < len(chosen) < len(self.changes)
        return (chosen if part else self.changes), part

    def update_buttons(self) -> None:
        v, h = self.version, self.history
        changes, part = self._to_undo()
        label = "Undo selected items" if part else "Undo this change"
        if label != self.undo_btn.GetLabel():
            self.undo_btn.SetLabel(label)
        set_enabled(self.undo_btn, h is not None and any(restore.can_undo(d, h.now)
                                                         for d in changes))
        set_enabled(self.back_btn, h is not None and v is not None and v.tree != h.now)
        set_enabled(self.forget_btn, h is not None and v is not None
                    and v.number > h.versions[0].number)

    # ================================================================ actions
    def on_undo(self) -> None:
        changes, part = self._to_undo()
        only: Optional[Set[Key]] = {(d.kind, d.name) for d in changes} if part else None
        self.window.undo(self.version, only)
