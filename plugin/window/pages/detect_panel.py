"""Panel over the Libraries page: the KiCad libraries that the user already has.

It opens on the libraries of the project and of the global tables of KiCad. The user can also
search a folder. Each library has a tick, what it holds, and what to check before it is added.
"Add" only fills in the settings of the page: nothing is written before "Save".

The panel calls the window (detect_libraries) and gives the chosen settings to the page.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable, Collection, List, Optional, Tuple

import wx

from kimport.libraries.detect import Found
from kimport.libraries.profile import LibraryProfile, display_path
from window.controls.theme import Dark, dress, set_enabled
from window.controls.widgets import ScrolledPage

if TYPE_CHECKING:
    from window.main_window import MainFrame

LOOKING = "Looking for your libraries…"
KNOWN = "Already in kimport."
SAME_NAME = "kimport has another library with this name."
LEFT_OUT = ("The libraries that come with KiCad or its package manager are not listed: an update "
            "would replace them.")


def count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


class DetectPanel(wx.Panel):
    def __init__(self, parent, window: "MainFrame", on_add: Callable[[List[LibraryProfile]], None],
                 on_close: Callable[[], None]):
        super().__init__(parent, style=wx.BORDER_SIMPLE | wx.TAB_TRAVERSAL)
        self.window, self.on_add, self.on_close = window, on_add, on_close
        self.project: Optional[Path] = None
        self.known: Collection[str] = ()           # files of the libraries of the page
        self.names: Collection[str] = ()           # their names, in small letters
        self.rows: List[Tuple[wx.CheckBox, Found]] = []
        self.request = 0                           # only the last search is shown
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        v = wx.BoxSizer(wx.VERTICAL)
        row = wx.BoxSizer(wx.HORIZONTAL)
        title = wx.StaticText(self, label="Your KiCad libraries")
        title.SetFont(title.GetFont().Bold().Larger())
        row.Add(title, 1, wx.ALIGN_CENTER_VERTICAL)
        self.close_btn = wx.Button(self, label="Close")
        self.close_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_close())
        row.Add(self.close_btn, 0)
        v.Add(row, 0, wx.EXPAND | wx.ALL, 10)
        self.hint = wx.StaticText(self, label=LOOKING)
        v.Add(self.hint, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.body = ScrolledPage(self, style=wx.VSCROLL | wx.TAB_TRAVERSAL)
        self.body.SetSizer(wx.BoxSizer(wx.VERTICAL))
        v.Add(self.body, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        note = wx.StaticText(self, label=LEFT_OUT)
        note.SetForegroundColour(Dark.MUTED)
        v.Add(note, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.folder_btn = wx.Button(self, label="Search a folder…")
        self.folder_btn.SetToolTip("For the libraries that are not in KiCad yet. The sub-folders "
                                   "are searched too.")
        self.folder_btn.Bind(wx.EVT_BUTTON, self.on_folder)
        self.all_box = wx.CheckBox(self, label="Select all")
        self.all_box.Bind(wx.EVT_CHECKBOX, self.on_all)
        # Wide enough for any number: the button does not move the others.
        self.add_btn = wx.Button(self, label="Add 000 libraries")
        self.add_btn.SetMinSize(self.add_btn.GetBestSize())
        self.add_btn.Bind(wx.EVT_BUTTON, self.on_add_clicked)
        row.Add(self.folder_btn, 0)
        row.Add(self.all_box, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 12)
        row.AddStretchSpacer()
        row.Add(self.add_btn, 0)
        v.Add(row, 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizer(v)

    # ------------------------------------------------------------ search
    def open(self, project: str, known: Collection[str], names: Collection[str]) -> None:
        self.project = Path(project) if project else None
        self.known, self.names = set(known), {n.lower() for n in names}
        self.search(None)

    def search(self, folder: Optional[Path]) -> None:
        self.request += 1
        self.fill([])
        self.say(f"Looking in {folder}…" if folder else LOOKING)
        self.window.detect_libraries(
            self.project, folder,
            lambda ok, res, n=self.request: self._received(n, folder, ok, res))

    def _received(self, request: int, folder: Optional[Path], ok: bool, res) -> None:
        if not self or request != self.request:    # closed, or another search since
            return
        if not ok:
            self.say(f"Cannot search: {res}", error=True)
            return
        self.fill(res)
        where = str(folder) if folder else (
            f"the project {self.project.name} and the global tables of KiCad" if self.project
            else "the global tables of KiCad")
        self.say(f"Found in {where}:" if res else f"No library found in {where}.")

    def on_folder(self, _) -> None:
        with wx.DirDialog(self, "Choose the folder of your KiCad libraries",
                          defaultPath=str(self.project or ""),
                          style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST) as dialog:
            chosen = dialog.GetPath() if dialog.ShowModal() == wx.ID_OK else ""
        if chosen:
            self.search(Path(chosen))

    # ------------------------------------------------------------ display
    def fill(self, found: List[Found]) -> None:
        self.body.Freeze()
        try:
            self.body.DestroyChildren()
            sizer = self.body.GetSizer()
            sizer.Clear()
            self.rows = []
            for f in found:
                self._row(sizer, f)
            dress(self.body)
            self.body.Layout()
            self.body.FitInside()
            self.body.Scroll(0, 0)
        finally:
            self.body.Thaw()
        self.update_buttons()

    def _row(self, sizer: wx.Sizer, f: Found) -> None:
        refused = (KNOWN if self.known.intersection(f.files) else f.refused
                   or (SAME_NAME if f.scope and f.name.lower() in self.names else ""))
        box = wx.CheckBox(self.body, label=f.name)
        box.SetFont(box.GetFont().Bold())
        box.SetValue(not refused)
        box.Bind(wx.EVT_CHECKBOX, lambda e: self.update_buttons())
        set_enabled(box, not refused)
        self.rows.append((box, f))
        sizer.Add(box, 0, wx.TOP, 10)
        if f.profile is not None:
            self._line(sizer, ", ".join((
                display_path(f.profile.root, self.project), count(f.symbol_count, "symbol"),
                count(f.footprint_count, "footprint"))) + (f", 3D models in {f.models}"
                                                          if f.models else ""), Dark.MUTED)
        if refused:
            self._line(sizer, refused[0].upper() + refused[1:], Dark.MUTED)
        else:
            for note in f.notes:
                self._line(sizer, f"⚠ To check: {note}", Dark.WARN)

    def _line(self, sizer: wx.Sizer, text: str, colour: wx.Colour) -> None:
        label = wx.StaticText(self.body, label=text)
        label.SetForegroundColour(colour)
        left = self.FromDIP(22)
        label.Wrap(max(self.FromDIP(300), self.body.GetClientSize().width - left
                       - self.FromDIP(20)))
        sizer.Add(label, 0, wx.LEFT, left)

    def say(self, text: str, error: bool = False) -> None:
        self.hint.SetForegroundColour(Dark.ERROR if error else Dark.FG)
        self.hint.SetLabel(text)
        self.Layout()

    def chosen(self) -> List[LibraryProfile]:
        return [f.profile for box, f in self.rows if box.GetValue() and f.profile is not None]

    def update_buttons(self) -> None:
        usable = [box for box, _ in self.rows if box.IsEnabled()]
        n = len(self.chosen())
        label = f"Add {n} librar{'y' if n == 1 else 'ies'}" if n else "Add"
        if label != self.add_btn.GetLabel():
            self.add_btn.SetLabel(label)
        set_enabled(self.add_btn, n > 0)
        self.all_box.SetValue(bool(usable) and n == len(usable))
        set_enabled(self.all_box, bool(usable))

    # ------------------------------------------------------------ actions
    def on_all(self, evt) -> None:
        for box, _ in self.rows:
            if box.IsEnabled():
                box.SetValue(evt.IsChecked())
        self.update_buttons()

    def on_add_clicked(self, _) -> None:
        chosen = self.chosen()
        self.on_close()
        self.on_add(chosen)

    def _on_key(self, evt) -> None:
        if evt.GetKeyCode() == wx.WXK_ESCAPE:
            self.on_close()
        else:
            evt.Skip()
