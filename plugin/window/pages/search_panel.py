"""Results of the search by part number, shown in the Import step in place of the archives.

Each row starts with two small buttons: "+" makes an archive of the result and adds it to the
list of archives, the arrow opens its source. "Import" does the same as "+", then prepares the
archive: the Standardize step opens.
The buttons of the web sites open the page of the component in the browser, for the sources
that need an account; the archive is then found in the Downloads folder.

The panel reads the session and calls the window (add_found, import_found, open_site,
open_page, set_online_search).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, List, Optional

import wx

from kimport.app.session import Session
from kimport.search.easyeda import TERMS
from kimport.search.found import LIBRARY, Found
from kimport.search.sites import SITES, is_web
from window.controls import drawings
from window.controls.button_list import ButtonList
from window.controls.sorting import ColumnSort
from window.controls.theme import set_enabled

if TYPE_CHECKING:
    from window.main_window import MainFrame


class SearchPanel(wx.Panel):
    COLS = (("Part number", 170), ("Found in", 190), ("Manufacturer", 130), ("Package", 170),
            ("Contents", 185), ("Description", 330))

    def __init__(self, parent, session: Session, window: "MainFrame",
                 on_close: Callable[[], None]):
        super().__init__(parent)
        self.session, self.window = session, window
        self.results: List[Found] = []
        v = wx.BoxSizer(wx.VERTICAL)
        self.list = ButtonList(self, 2, self.COLS, self.on_row_button, self.row_tip)
        self.list.SetMinSize(self.FromDIP(wx.Size(300, 120)))
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: self.update_buttons())
        self.list.Bind(wx.EVT_LIST_ITEM_DESELECTED, lambda e: self.update_buttons())
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self.on_import(None))
        # Best match first, until a title is clicked.
        self.sorter = ColumnSort(self.list, self.refresh, first=2)
        v.Add(self.list, 1, wx.EXPAND)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.import_btn = wx.Button(self, label="Import  →")
        self.import_btn.Bind(wx.EVT_BUTTON, self.on_import)
        self.sheet_btn = wx.Button(self, label="Datasheet")
        self.sheet_btn.SetToolTip("Open the datasheet in the browser")
        self.sheet_btn.Bind(wx.EVT_BUTTON,
                            lambda e: window.open_page(self.selected().datasheet))
        self.online = wx.CheckBox(self, label="Search EasyEDA / LCSC too")
        self.online.SetToolTip("The part number is sent to easyeda.com. When off, only your "
                               "libraries and those of KiCad are searched.\nThe models keep the terms "
                               f"of EasyEDA: {TERMS}")
        self.online.Bind(wx.EVT_CHECKBOX,
                         lambda e: window.set_online_search(self.online.GetValue()))
        close = wx.Button(self, label="Back to the archives")
        close.Bind(wx.EVT_BUTTON, lambda e: on_close())
        row.Add(self.import_btn, 0, wx.RIGHT, 6)
        row.Add(self.sheet_btn, 0, wx.RIGHT, 12)
        row.Add(self.online, 0, wx.ALIGN_CENTER_VERTICAL)
        row.AddStretchSpacer()
        row.Add(close, 0)
        v.Add(row, 0, wx.EXPAND | wx.TOP, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self, label="Download it yourself from:"), 0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.site_btns = []
        for site in SITES:
            button = wx.Button(self, label=site.name)
            button.SetToolTip(f"Search on {site.name} in the browser. {site.hint}: "
                              "kimport takes the archive from the Downloads folder.")
            button.Bind(wx.EVT_BUTTON, lambda e, s=site: window.open_site(s, self.wanted()))
            self.site_btns.append(button)
            row.Add(button, 0, wx.RIGHT, 6)
        v.Add(row, 0, wx.EXPAND | wx.TOP, 8)
        self.SetSizer(v)

    def refresh(self) -> None:
        """Redraw the results; keeps the selection."""
        keep = self.selected()
        self.results = self.sorter.sort(self.session.finder.results, self._texts)
        self.list.Freeze()
        try:
            self.list.DeleteAllItems()
            for i, f in enumerate(self.results):
                self.list.add_row(self._icons(f), self._texts(f))
                if f == keep:
                    self.list.Select(i)
        finally:
            self.list.Thaw()
        self.online.SetValue(self.session.cfg.online_search)
        self.update_buttons()

    @staticmethod
    def _texts(f: Found):
        return (f.reference, f.origin, f.manufacturer, f.package, f.contents, f.description)

    def selected(self) -> Optional[Found]:
        i = self.list.GetFirstSelected()
        return self.results[i] if 0 <= i < len(self.results) else None

    def wanted(self) -> str:
        """Part number to look for on a web site."""
        found = self.selected()
        return found.reference if found else self.session.finder.text

    # ----------------------------------------------------------- buttons of a row
    def _can_add(self, found: Found) -> bool:
        return (found.source != LIBRARY and not self.window.fetching(found)
                and self.session.archive_row(found) is None)

    def _icons(self, found: Found) -> tuple:
        added = self.session.archive_row(found) is not None
        return (drawings.ADDED if added else drawings.ADD if self._can_add(found)
                else drawings.ADD_OFF, drawings.OPEN if found.page else drawings.OPEN_OFF)

    def row_tip(self, row: int, button: int) -> str:
        """What a click would do, or why it does nothing."""
        found = self.results[row]
        if button == 1:
            return ("" if not found.page else "Open the page of the part in the browser"
                    if is_web(found.page) else "Show the library in its folder")
        if self._can_add(found):
            return "Add to the archives"
        return (f"Already in {found.origin}" if found.source == LIBRARY else "Downloading…"
                if self.window.fetching(found) else "Already in the archives")

    def on_row_button(self, row: int, button: int) -> None:
        found = self.results[row]
        if button == 1:
            if found.page:
                self.window.open_page(found.page)
        elif self._can_add(found):
            self.window.add_found(found)

    # ----------------------------------------------------------- buttons of the page
    def update_buttons(self) -> None:
        found = self.selected()
        name = self.session.active_name()
        set_enabled(self.import_btn, found is not None and self.session.can_import(found)
                    and not self.window.fetching(found))
        label = f"Import into {name}  →" if name else "Import  →"
        if label != self.import_btn.GetLabel():
            self.import_btn.SetLabel(label)
            self.Layout()
        set_enabled(self.sheet_btn, bool(found and is_web(found.datasheet)))
        for button in self.site_btns:
            set_enabled(button, bool(self.wanted()))

    def on_import(self, _):
        if self.import_btn.IsEnabled():
            self.window.import_found(self.selected())
