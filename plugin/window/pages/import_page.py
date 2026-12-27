"""Second step of the window: bring components in.

One row per archive (or component folder), with the libraries that hold it.
Archives are dropped on the dashed area or on the list, or chosen by clicking
the dashed area. "Import selected" stages the selected rows for the active
library and opens the Standardize step. Nothing is written before "Apply" in the Review step.

A search by part number shows its results (``search_panel``) in place of the list. The
"Sources…" button shows where to search in a panel over the page (``sources_panel``).

The page reads the session and calls the window for every action (add_archives,
stage, forget_rows, set_watching, search).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, List, Optional

import wx

from kimport.app.session import Session
from kimport.importing.catalog import ArchiveRow
from window.controls.cover import Cover
from window.controls.drawings import DropZone, PathDrop
from window.controls.sorting import ColumnSort
from window.controls.theme import Dark, set_enabled
from window.controls.widgets import LogView
from window.pages.search_panel import SearchPanel
from window.pages.sources_panel import SourcesPanel

if TYPE_CHECKING:
    from window.main_window import MainFrame


class ImportPage(wx.Panel):
    COLS = (("Archive", 220), ("Source", 230), ("Reference", 150), ("Libraries", 150),
            ("Status", 90), ("Date", 120))

    def __init__(self, parent, session: Session, window: "MainFrame",
                 on_next: Callable[[], None]):
        super().__init__(parent)
        self.session, self.window = session, window
        self.rows: List[ArchiveRow] = []
        self.main = main = wx.Panel(self)
        self.cover = Cover(self, self.close_sources)
        self.sources = SourcesPanel(self.cover, session, window, self.close_sources)
        self.cover.hold(self.sources)
        v = wx.BoxSizer(wx.VERTICAL)

        search = wx.BoxSizer(wx.HORIZONTAL)
        search.Add(wx.StaticText(main, label="Find a part number:"), 0,
                   wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.search = wx.TextCtrl(main, style=wx.TE_PROCESS_ENTER)
        self.search.SetHint("For example NE555P")
        self.search.Bind(wx.EVT_TEXT, lambda e: self.update_buttons())
        self.search.Bind(wx.EVT_TEXT_ENTER, self.on_search)
        search.Add(self.search, 1, wx.RIGHT, 6)
        self.search_btn = wx.Button(main, label="Search")
        self.search_btn.Bind(wx.EVT_BUTTON, self.on_search)
        search.Add(self.search_btn, 0, wx.RIGHT, 6)
        self.sources_btn = wx.Button(main, label="Sources…")
        self.sources_btn.SetToolTip("Choose where to search: the KiCad libraries, EasyEDA / LCSC, "
                                    "and other libraries of yours")
        self.sources_btn.Bind(wx.EVT_BUTTON, lambda e: self.open_sources())
        search.Add(self.sources_btn, 0)
        v.Add(search, 0, wx.EXPAND | wx.ALL, 8)
        self.results = SearchPanel(main, session, window, self.show_archives)
        self.results.Hide()
        v.Add(self.results, 3, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        self.drop = DropZone(main, window.add_archives)
        v.Add(self.drop, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        self.list = wx.ListCtrl(main, style=wx.LC_REPORT)
        for i, (c, w) in enumerate(self.COLS):
            self.list.InsertColumn(i, c, width=self.FromDIP(w))
        self.list.SetMinSize(self.FromDIP(wx.Size(300, 120)))
        self.list.SetDropTarget(PathDrop(window.add_archives))
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_selection)
        self.list.Bind(wx.EVT_LIST_ITEM_DESELECTED, self.on_selection)
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self.on_import(None))
        self.list.Bind(wx.EVT_CONTEXT_MENU, self.on_context_menu)
        self.sorter = ColumnSort(self.list, lambda: self.refresh())
        self.list.Bind(wx.EVT_KEY_DOWN, self.on_list_key)
        v.Add(self.list, 2, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.import_btn = wx.Button(main, label="Import selected  →")
        self.import_btn.Bind(wx.EVT_BUTTON, self.on_import)
        self.forget_btn = wx.Button(main, label="Forget selected")
        self.forget_btn.SetToolTip("Remove from this list: kimport no longer tracks the "
                                   "component. Its files stay in the libraries (remove them "
                                   "in the Review step).")
        self.forget_btn.Bind(wx.EVT_BUTTON, self.on_forget)
        row.Add(self.import_btn, 0, wx.RIGHT, 6)
        row.Add(self.forget_btn, 0, wx.RIGHT, 12)
        self.watch = wx.CheckBox(main, label="Watch the Downloads folder")
        self.watch.Bind(wx.EVT_CHECKBOX, lambda e: window.set_watching(self.watch.GetValue()))
        row.Add(self.watch, 0, wx.ALIGN_CENTER_VERTICAL)
        row.AddStretchSpacer()
        nxt = wx.Button(main, label="Next: Standardize  →")
        nxt.Bind(wx.EVT_BUTTON, lambda e: on_next())
        row.Add(nxt, 0)
        v.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.archives = (self.drop, self.list, row)     # hidden while the results are shown

        self.log = LogView(main)
        self.log.SetMinSize(self.FromDIP(wx.Size(-1, 110)))
        v.Add(self.log, 1, wx.EXPAND | wx.ALL, 8)
        main.SetSizer(v)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(main, 1, wx.EXPAND)
        outer.Add(self.cover, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.update_buttons()

    # ----------------------------------------------------------- search
    def on_search(self, _):
        if self.search_btn.IsEnabled():
            self._show_results(True)
            self.window.search(self.search.GetValue())

    def open_sources(self) -> None:
        self.sources.open()
        self.cover.take(self)
        self._swap(True)
        self.sources.new.SetFocus()

    def close_sources(self, leaving: bool = False) -> None:
        """Stays open if a path cannot be used, unless the user is ``leaving`` the page."""
        if self.cover.IsShown() and (self.sources.finish() or leaving):
            self._swap(False)
            self.window.sources_closed()

    def _swap(self, sources: bool) -> None:
        self.cover.Show(sources)
        self.main.Show(not sources)
        self.Layout()

    def show_archives(self) -> None:
        if self.results.IsShown():
            self._show_results(False)
            self.say("")
            self.refresh()

    def _show_results(self, on: bool) -> None:
        """In one drawing: otherwise Windows moves the log together with its pixels, and some of
        them stay on the results."""
        self.main.Freeze()
        try:
            self.results.Show(on)
            for item in self.archives:
                self.main.GetSizer().Show(item, not on)
            self.main.Layout()
        finally:
            self.main.Thaw()
        self.main.Refresh()

    # ----------------------------------------------------------- list
    def refresh(self, select: Optional[List[ArchiveRow]] = None) -> None:
        """Redraw the list; keeps the selection unless ``select`` is given."""
        if self.results.IsShown():
            self.results.refresh()
        keep = {id(r) for r in (select if select is not None else self.selected())}
        self.rows = self.sorter.sort(self.session.rows, lambda r: r.row())
        self.list.Freeze()
        try:
            self.list.DeleteAllItems()
            for i, r in enumerate(self.rows):
                for col, text in enumerate(r.row()):
                    if col == 0:
                        self.list.InsertItem(i, text)
                    else:
                        self.list.SetItem(i, col, text)
                colour = Dark.ROWS.get(r.status)
                if colour is not None:
                    self.list.SetItemBackgroundColour(i, colour)
                    self.list.SetItemTextColour(i, Dark.FG)
                if id(r) in keep:
                    self.list.Select(i)
        finally:
            self.list.Thaw()
        if select:
            last = max(i for i, r in enumerate(self.rows) if id(r) in keep) if keep & {
                id(r) for r in self.rows} else -1
            if last >= 0:
                self.list.EnsureVisible(last)
        self.update_buttons()

    def selected(self) -> List[ArchiveRow]:
        out, i = [], self.list.GetFirstSelected()
        while i != -1:
            if i < len(self.rows):
                out.append(self.rows[i])
            i = self.list.GetNextSelected(i)
        return out

    def update_buttons(self) -> None:
        set_enabled(self.search_btn, bool(self.search.GetValue().strip()))
        if self.results.IsShown():
            self.results.update_buttons()
        sel = self.selected()
        target = self.session.active_name()
        importable = any(not r.busy and not r.error and r.available and target not in r.staged
                         for r in sel)
        set_enabled(self.import_btn, importable and bool(target))
        self.import_btn.SetLabel(f"Import selected into {target}  →" if target
                                 else "Import selected  →")
        set_enabled(self.forget_btn, any(not r.busy for r in sel))
        self.main.Layout()

    def on_selection(self, _):
        self.show_detail()
        self.update_buttons()

    def show_detail(self) -> None:
        """What is known of the selected archive, in the log."""
        sel = self.selected()
        if len(sel) == 1 and not self.results.IsShown():
            self.say(sel[0].detail)

    def say(self, text: str) -> None:
        self.log.SetValue(text)

    # ----------------------------------------------------------- actions
    def on_import(self, _):
        if self.import_btn.IsEnabled():
            self.window.stage(self.selected())

    def on_forget(self, _):
        if self.forget_btn.IsEnabled():
            self.window.forget_rows([r for r in self.selected() if not r.busy])

    def copy_selection(self) -> None:
        rows = ["\t".join(r.row()) for r in self.selected()]
        if rows and wx.TheClipboard.Open():
            wx.TheClipboard.SetData(wx.TextDataObject("\n".join(rows)))
            wx.TheClipboard.Close()

    def on_list_key(self, evt):
        key = evt.GetKeyCode()
        if evt.ControlDown() and key == ord("C"):
            self.copy_selection()
        elif evt.ControlDown() and key == ord("A"):
            for i in range(self.list.GetItemCount()):
                self.list.Select(i)
        elif key == wx.WXK_DELETE:
            self.on_forget(None)
        else:
            evt.Skip()

    def on_context_menu(self, _):
        menu = wx.Menu()
        menu.Bind(wx.EVT_MENU, lambda e: self.copy_selection(), menu.Append(wx.ID_COPY, "Copy"))
        menu.AppendSeparator()
        item = menu.Append(wx.ID_ANY, self.import_btn.GetLabel().replace("  →", ""))
        item.Enable(self.import_btn.IsEnabled())
        menu.Bind(wx.EVT_MENU, self.on_import, item)
        item = menu.Append(wx.ID_ANY, "Forget (remove from this list)\tDel")
        item.Enable(self.forget_btn.IsEnabled())
        menu.Bind(wx.EVT_MENU, self.on_forget, item)
        self.list.PopupMenu(menu)
        menu.Destroy()
