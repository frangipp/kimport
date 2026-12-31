"""Panel over the Import page: where the search by part number looks for components.

A tick switches a source on or off. The paths of the libraries of KiCad can be read and copied.
The user writes the paths of other libraries, for example the ones shared by a team: a folder, or
one ``.kicad_sym`` file. Each change is saved at once; the search is done again when the panel
closes.

The panel reads the session and calls the window (set_source, add_search_folder,
change_search_folder, remove_search_folder, describe_source, open_page).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable, Dict, List, Optional

import wx

from kimport.app.session import Session
from kimport.search.easyeda import TERMS
from kimport.search.found import EASYEDA, KICAD
from window.controls.theme import Dark, dress, set_enabled
from window.controls.widgets import CopyableText, ScrolledPage

if TYPE_CHECKING:
    from window.main_window import MainFrame

HINT = "Each change is saved at once."
ADD = "Add other libraries: write the full path of their folder, or of a .kicad_sym file."


class LibraryLine:
    """One of the other libraries: a tick, its path that can be edited, and what it holds."""

    def __init__(self, parent: wx.Window, panel: "SourcesPanel", path: str, on: bool):
        self.panel, self.path = panel, path
        self.box = wx.CheckBox(parent)
        self.box.SetValue(on)
        self.box.SetToolTip("Search in these libraries")
        self.box.Bind(wx.EVT_CHECKBOX,
                      lambda e: panel.window.set_source(self.path, e.IsChecked()))
        # wx.CallAfter: a change may draw the panel again, and delete the control in use.
        self.field = wx.TextCtrl(parent, value=path, style=wx.TE_PROCESS_ENTER)
        self.field.Bind(wx.EVT_TEXT_ENTER, lambda e: wx.CallAfter(self._changed))
        self.field.Bind(wx.EVT_KILL_FOCUS, lambda e: (e.Skip(), wx.CallAfter(self._changed)))
        browse = wx.Button(parent, label="Browse…")
        browse.Bind(wx.EVT_BUTTON, lambda e: panel.browse(
            self.field, lambda: wx.CallAfter(self._changed)))
        self.remove_btn = wx.Button(parent, label="Remove")
        self.remove_btn.SetToolTip("No longer search here. The files are not touched.")
        self.remove_btn.Bind(wx.EVT_BUTTON, lambda e: wx.CallAfter(panel.remove, self))
        self.state = wx.StaticText(parent, label="")

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.box, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        row.Add(self.field, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        row.Add(browse, 0, wx.RIGHT, 6)
        row.Add(self.remove_btn, 0)
        self.sizer = wx.BoxSizer(wx.VERTICAL)
        self.sizer.Add(row, 0, wx.EXPAND)
        self.sizer.AddSpacer(3)
        self.sizer.Add(self.state, 0, wx.LEFT, parent.FromDIP(22))

    def _changed(self) -> None:
        if self.panel:                             # the window may be closed
            self.panel.change(self)

    def show(self, path: str) -> None:
        self.path = path
        self.field.ChangeValue(path)
        self.describe()

    def describe(self) -> None:
        self._tell("Reading…")
        self.panel.window.describe_source(
            self.path, lambda text, ok, path=self.path: self._described(path, text, ok))

    def _described(self, path: str, text: str, ok: bool) -> None:
        if self.state and path == self.path:       # neither removed nor changed meanwhile
            self._tell(text if ok else f"⚠ {text}", Dark.MUTED if ok else Dark.WARN)

    def _tell(self, text: str, colour: wx.Colour = Dark.MUTED) -> None:
        self.state.SetForegroundColour(colour)
        self.state.SetLabel(text)


class SourcesPanel(wx.Panel):
    def __init__(self, parent, session: Session, window: "MainFrame",
                 on_close: Callable[[], None]):
        super().__init__(parent, style=wx.BORDER_SIMPLE | wx.TAB_TRAVERSAL)
        self.session, self.window, self.on_close = session, window, on_close
        self.boxes: Dict[str, wx.CheckBox] = {}        # KiCad and EasyEDA
        self.lines: List[LibraryLine] = []             # the other libraries
        self.kicad_paths: List[CopyableText] = []
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        v = wx.BoxSizer(wx.VERTICAL)
        row = wx.BoxSizer(wx.HORIZONTAL)
        title = wx.StaticText(self, label="Where to search")
        title.SetFont(title.GetFont().Bold().Larger())
        row.Add(title, 1, wx.ALIGN_CENTER_VERTICAL)
        self.close_btn = wx.Button(self, label="Close")
        self.close_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_close())
        row.Add(self.close_btn, 0)
        v.Add(row, 0, wx.EXPAND | wx.ALL, 10)
        self.hint = wx.StaticText(self, label=HINT)
        v.Add(self.hint, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.body = ScrolledPage(self, style=wx.VSCROLL | wx.TAB_TRAVERSAL)
        self.body.SetSizer(wx.BoxSizer(wx.VERTICAL))
        v.Add(self.body, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        # The line that adds a library stays in place while the others are drawn again.
        v.Add(wx.StaticText(self, label=ADD), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.new = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.new.Bind(wx.EVT_TEXT, lambda e: self.update_buttons())
        self.new.Bind(wx.EVT_TEXT_ENTER, lambda e: self.add())
        browse = wx.Button(self, label="Browse…")
        browse.Bind(wx.EVT_BUTTON, lambda e: self.browse(self.new, self.add))
        self.add_btn = wx.Button(self, label="Add")
        self.add_btn.Bind(wx.EVT_BUTTON, lambda e: self.add())
        row.Add(self.new, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        row.Add(browse, 0, wx.RIGHT, 6)
        row.Add(self.add_btn, 0)
        v.Add(row, 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizer(v)

    # ------------------------------------------------------------ display
    def open(self) -> None:
        self.new.ChangeValue("")
        self.say(HINT)
        self.fill()

    def fill(self) -> None:
        """Draw the sources again: after one was added, changed or removed."""
        self.body.Freeze()
        try:
            self.body.DestroyChildren()
            sizer = self.body.GetSizer()
            sizer.Clear()
            self.boxes, self.lines, self.kicad_paths = {}, [], []
            self._built_in(sizer)
            self._personal(sizer)
            dress(self.body)
            self.body.Layout()
            self.body.FitInside()
        finally:
            self.body.Thaw()
        self.update_buttons()
        for line in self.lines:
            line.describe()

    def _built_in(self, sizer: wx.Sizer) -> None:
        cfg, kicad = self.session.cfg, self.session.finder.kicad
        self._tick(sizer, "", "Your libraries (always searched, see the Libraries step)", True)
        self._paths(sizer, [(lib.name, lib.root) for lib in self.session.libraries.values()])
        if kicad.available:
            self._tick(sizer, KICAD, "KiCad libraries", cfg.kicad_search)
            self.kicad_paths = self._paths(sizer, [
                ("Symbols", kicad.symbols), ("Footprints", kicad.footprints),
                ("3D models", kicad.models)])
        else:
            self._tick(sizer, "", "KiCad libraries (not found on this computer)", False)
        box = self._tick(sizer, EASYEDA, "EasyEDA / LCSC (online: the part number is sent to "
                         "easyeda.com)", cfg.online_search)
        box.SetToolTip(f"The models keep the terms of EasyEDA: {TERMS}")

    def _tick(self, sizer: wx.Sizer, source: str, label: str, on: bool) -> wx.CheckBox:
        """Without ``source``, the user cannot change it."""
        box = wx.CheckBox(self.body, label=label)
        box.SetValue(on)
        box.Bind(wx.EVT_CHECKBOX, lambda e: self.window.set_source(source, e.IsChecked()))
        set_enabled(box, bool(source))
        if source:
            self.boxes[source] = box
        sizer.Add(box, 0, wx.TOP, 10)
        return box

    def _paths(self, sizer: wx.Sizer, paths) -> List[CopyableText]:
        """Paths that can be read, copied and opened."""
        grid = wx.FlexGridSizer(cols=3, vgap=3, hgap=8)
        grid.AddGrowableCol(1, 1)
        texts = []
        for name, path in paths:
            there = path is not None and Path(path).is_dir()
            label = wx.StaticText(self.body, label=name)
            label.SetForegroundColour(Dark.MUTED)
            text = CopyableText(self.body)
            text.set(str(path) if there else "not installed")
            show = wx.Button(self.body, label="Show")
            show.SetToolTip("Show the folder in the file explorer")
            show.Bind(wx.EVT_BUTTON, lambda e, p=path: self.window.open_page(str(p)))
            set_enabled(show, there)
            grid.Add(label, 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(text, 1, wx.EXPAND | wx.ALIGN_CENTER_VERTICAL)
            grid.Add(show, 0)
            texts.append(text)
        sizer.AddSpacer(4)
        sizer.Add(grid, 0, wx.EXPAND | wx.LEFT, self.FromDIP(22))
        return texts

    def _personal(self, sizer: wx.Sizer) -> None:
        head = wx.StaticText(self.body, label="Other libraries")
        head.SetFont(head.GetFont().Bold())
        sizer.Add(head, 0, wx.TOP, 16)
        folders = self.session.cfg.search_folders
        if not folders:
            none = wx.StaticText(self.body, label="None yet.")
            none.SetForegroundColour(Dark.MUTED)
            sizer.Add(none, 0, wx.TOP, 6)
        for path, on in folders.items():
            line = LibraryLine(self.body, self, path, on)
            sizer.Add(line.sizer, 0, wx.EXPAND | wx.TOP, 8)
            self.lines.append(line)

    def say(self, text: str, error: bool = False) -> None:
        self.hint.SetForegroundColour(Dark.ERROR if error else Dark.MUTED)
        self.hint.SetLabel(text)
        self.Layout()

    def update_buttons(self) -> None:
        set_enabled(self.add_btn, bool(self.new.GetValue().strip()))

    # ------------------------------------------------------------ editing
    def browse(self, field: wx.TextCtrl, then: Callable[[], None]) -> None:
        with wx.DirDialog(self, "Choose a folder of KiCad libraries",
                          defaultPath=field.GetValue(), style=wx.DD_DEFAULT_STYLE) as dialog:
            chosen = dialog.GetPath() if dialog.ShowModal() == wx.ID_OK else ""
        if chosen:
            field.ChangeValue(chosen)
            then()

    def add(self) -> bool:
        """Returns False if the path was refused: it stays in the field."""
        if not self.new.GetValue().strip():
            return True
        problem = self.window.add_search_folder(self.new.GetValue())
        if not problem:
            self.new.ChangeValue("")
            self.fill()
            self.body.Scroll(0, self.body.GetScrollRange(wx.VERTICAL))
        return self._told(problem)

    def change(self, line: "LibraryLine") -> bool:
        """The path of a library was edited. Returns False if the new one was refused."""
        written = line.field.GetValue() if line in self.lines else line.path
        if written == line.path:
            return True
        before = list(self.session.cfg.search_folders)
        problem = self.window.change_search_folder(line.path, written)
        if not problem:
            after = list(self.session.cfg.search_folders)
            if len(after) == len(before):          # not drawn again: a click may be under way
                line.show(after[before.index(line.path)])
            else:                                  # the new folder holds another one of the list
                self.fill()
        return self._told(problem)

    def remove(self, line: "LibraryLine") -> None:
        if line in self.lines:
            self.window.remove_search_folder(line.path)
            self.fill()
            self.say(HINT)

    def _told(self, problem: Optional[str]) -> bool:
        self.say(problem or HINT, error=bool(problem))
        return not problem

    def _on_key(self, evt) -> None:
        if evt.GetKeyCode() == wx.WXK_ESCAPE:
            self.new.ChangeValue("")               # gives up what is being typed
            for line in self.lines:
                line.field.ChangeValue(line.path)
            self.on_close()
        else:
            evt.Skip()

    def finish(self) -> bool:
        """The panel is about to close: keep what was typed. Returns False if a path cannot be
        used, for the user to correct it."""
        return all([self.change(line) for line in list(self.lines)]) and self.add()
