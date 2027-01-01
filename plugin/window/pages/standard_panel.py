"""Panel over the Standardize page: the configuration that the active library follows.

The built-in configurations can only be read. "Duplicate" makes one that belongs to the user:
its changes are saved and applied to the pending imports at once. The panel reads the session
and calls the window (choose_standard, copy_standard, rename_standard, delete_standard,
set_value).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Dict, Optional

import wx

from kimport.app.session import Session
from kimport.standard.rules import RULES, SETTINGS, Setting
from window.controls.theme import Dark, set_enabled
from window.controls.widgets import DropDown, ScrolledPage

if TYPE_CHECKING:
    from window.main_window import MainFrame

COLUMNS = (("Symbol", ("symbol",)), ("Footprint and 3D model", ("footprint", "model")))
HINT = "Each change is saved and applied at once, to every library that follows it."
BUILT_IN_HINT = "This configuration is built in. Click Duplicate to make your own."
TYPING = 600         # ms without a key before a value is applied


class StandardPanel(wx.Panel):
    def __init__(self, parent, session: Session, window: "MainFrame",
                 on_close: Callable[[], None]):
        super().__init__(parent, style=wx.BORDER_SIMPLE | wx.TAB_TRAVERSAL)
        self.session, self.window, self.on_close = session, window, on_close
        self.boxes: Dict[str, wx.CheckBox] = {}
        self.fields: Dict[str, wx.TextCtrl] = {}
        self.lists: Dict[str, DropDown] = {}
        self.klc: list = []                        # values of the convention, beside ours
        self.shown = ""                            # configuration on display
        self._typed: Dict[str, float] = {}         # values to apply once the user stops
        self._timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda e: self.apply_typed(), self._timer)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        v = wx.BoxSizer(wx.VERTICAL)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.title = wx.StaticText(self, label="")
        self.title.SetFont(self.title.GetFont().Bold().Larger())
        row.Add(self.title, 1, wx.ALIGN_CENTER_VERTICAL)
        close = wx.Button(self, label="Close")
        close.Bind(wx.EVT_BUTTON, lambda e: self.on_close())
        row.Add(close, 0)
        v.Add(row, 0, wx.EXPAND | wx.ALL, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self, label="Configuration:"), 0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.choice = DropDown(self)
        self.choice.Bind(wx.EVT_CHOICE, lambda e: self._then(
            self.window.choose_standard, self.choice.GetStringSelection()))
        row.Add(self.choice, 0, wx.RIGHT, 6)
        self.copy = wx.Button(self, label="Duplicate")
        self.copy.SetToolTip("Make your own configuration from this one")
        self.copy.Bind(wx.EVT_BUTTON, lambda e: self._then(self.window.copy_standard))
        row.Add(self.copy, 0, wx.RIGHT, 6)
        self.delete = wx.Button(self, label="Delete")
        self.delete.SetToolTip("The libraries that follow it go back to the kimport one")
        self.delete.Bind(wx.EVT_BUTTON, lambda e: self._then(self.window.delete_standard))
        row.Add(self.delete, 0, wx.RIGHT, 14)
        row.Add(wx.StaticText(self, label="Name:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.name = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.name.Bind(wx.EVT_TEXT_ENTER, lambda e: self.rename())
        self.name.Bind(wx.EVT_KILL_FOCUS, self._on_name_left)
        row.Add(self.name, 1, wx.ALIGN_CENTER_VERTICAL)
        v.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self.hint = wx.StaticText(self, label=" ")
        v.Add(self.hint, 0, wx.EXPAND | wx.ALL, 10)

        self.body = ScrolledPage(self, style=wx.VSCROLL | wx.TAB_TRAVERSAL)
        columns = wx.BoxSizer(wx.HORIZONTAL)
        for title, kinds in COLUMNS:
            columns.Add(self._column(title, kinds), 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self.body.SetSizer(columns)
        v.Add(self.body, 1, wx.EXPAND | wx.BOTTOM, 6)
        self.SetSizer(v)

    # ------------------------------------------------------------ construction
    def _column(self, title: str, kinds) -> wx.Sizer:
        col = wx.BoxSizer(wx.VERTICAL)
        head = wx.StaticText(self.body, label=title)
        head.SetFont(head.GetFont().Bold().Larger())
        col.Add(head, 0, wx.BOTTOM, 4)
        for rule in RULES:
            if rule.kind not in kinds:
                continue
            label = f"{rule.label} (experimental)" if rule.experimental else rule.label
            col.Add(self._box(rule.id, label, rule.help), 0, wx.TOP, 8)
            under = wx.BoxSizer(wx.VERTICAL)       # its values, further to the right
            grid = wx.FlexGridSizer(cols=4, vgap=3, hgap=6)
            for s in rule.settings:
                if s.choices:
                    under.Add(self._list(s), 0, wx.TOP, 3)
                elif not isinstance(s.default, bool):
                    self._field(grid, s)
            if grid.GetItemCount():
                under.Add(grid, 0, wx.TOP, 3)
            for s in rule.settings:
                if isinstance(s.default, bool):
                    under.Add(self._box(s.id, s.label, s.help), 0, wx.TOP, 5)
            col.Add(under, 0, wx.LEFT, self.FromDIP(22))
        return col

    def _box(self, key: str, label: str, tip: str) -> wx.CheckBox:
        box = wx.CheckBox(self.body, label=label)
        box.SetToolTip(tip)
        box.Bind(wx.EVT_CHECKBOX, lambda e: self.window.set_value(key, e.IsChecked()))
        self.boxes[key] = box
        return box

    def _field(self, grid: wx.Sizer, s: Setting) -> None:
        field = wx.TextCtrl(self.body, size=self.FromDIP(wx.Size(58, -1)))
        tip = f"From {s.low:g} to {s.high:g} {s.unit}" + (f". {s.help}" if s.help else "")
        field.SetToolTip(tip)
        field.Bind(wx.EVT_TEXT, lambda e: self._on_typed(s))
        self.fields[s.id] = field
        klc = wx.StaticText(self.body, label=f"KLC: {s.klc:g}" if s.klc != s.default else "")
        self.klc.append(klc)
        for w in (wx.StaticText(self.body, label=s.label), field,
                  wx.StaticText(self.body, label=s.unit), klc):
            grid.Add(w, 0, wx.ALIGN_CENTER_VERTICAL)

    def _list(self, s: Setting) -> wx.Sizer:
        choice = DropDown(self.body, [label for _, label in s.choices])
        choice.SetToolTip(s.help)
        choice.Bind(wx.EVT_CHOICE, lambda e: self._then(
            self.window.set_value, s.id, s.choices[choice.GetSelection()][0]))
        self.lists[s.id] = choice
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self.body, label=s.label), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        row.Add(choice)
        return row

    # ------------------------------------------------------------ display
    def refresh(self) -> None:
        session = self.session
        name, values, mine = (session.standard_name(), session.standard_values(),
                              session.standard_can_change())
        other = name != self.shown                 # keep what is being typed otherwise
        self.shown = name
        self.title.SetLabel(f"Standard of {session.active_name()}")
        if self.choice.GetStrings() != session.cfg.standard_names():
            self.choice.SetItems(session.cfg.standard_names())
        self.choice.SetStringSelection(name)
        if other:
            self.name.ChangeValue(name)
        set_enabled(self.name, mine)
        set_enabled(self.delete, mine)
        for key, box in self.boxes.items():
            box.SetValue(bool(values[key]))
        for key, field in self.fields.items():
            if (other or not field.HasFocus()) and self._number(key) != values[key]:
                field.ChangeValue(f"{values[key]:g}")
        for key, choice in self.lists.items():
            choice.SetSelection([c for c, _ in SETTINGS[key].choices].index(values[key]))
        for rule in RULES:
            set_enabled(self.boxes[rule.id], mine)
            for s in rule.settings:
                set_enabled(self.boxes.get(s.id) or self.lists.get(s.id) or self.fields[s.id],
                            mine and bool(values[rule.id]))
        for text in self.klc:
            text.SetForegroundColour(Dark.MUTED)
        if other:
            self.say(HINT if mine else BUILT_IN_HINT)
        self.Layout()

    def say(self, text: str, error: bool = False) -> None:
        self.hint.SetLabel(text)
        self.hint.SetForegroundColour(Dark.ERROR if error else Dark.MUTED)
        self.hint.Refresh()

    # ------------------------------------------------------------ editing
    def _number(self, key: str) -> Optional[float]:
        """Value typed in a field; None if it cannot be used."""
        s = SETTINGS[key]
        try:
            value = float(self.fields[key].GetValue().strip().replace(",", "."))
        except ValueError:
            return None
        return value if s.low <= value <= s.high else None

    def _on_typed(self, s: Setting) -> None:
        value = self._number(s.id)
        if value is None:
            self._typed.pop(s.id, None)
            self.say(f"{s.label}: a number from {s.low:g} to {s.high:g} {s.unit} is expected",
                     error=True)
            return
        self.say(HINT)
        self._typed[s.id] = value
        self._timer.StartOnce(TYPING)

    def apply_typed(self) -> None:
        self._timer.Stop()
        typed, self._typed = self._typed, {}
        for key, value in typed.items():
            if value != self.session.standard_values()[key]:
                self.window.set_value(key, value)

    def _then(self, action: Callable, *args) -> None:
        """Run an action of the window once the values typed before are applied."""
        self.apply_typed()
        action(*args)

    def rename(self) -> None:
        if not self.session.standard_can_change():
            return
        error = self.window.rename_standard(self.name.GetValue())
        self.name.ChangeValue(self.session.standard_name())
        if error:
            self.say(f"Not renamed: {error}", error=True)

    def _on_name_left(self, evt) -> None:
        evt.Skip()
        wx.CallAfter(self._rename_if_shown, self.shown)

    def _rename_if_shown(self, name: str) -> None:
        if self and name == self.shown:            # not another configuration meanwhile
            self.rename()

    def _on_key(self, evt) -> None:
        key = evt.GetKeyCode()
        if key == wx.WXK_ESCAPE:
            self.on_close()
            return
        if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.apply_typed()
        evt.Skip()

    def finish(self) -> None:
        """The panel is about to close: keep what was typed."""
        self.apply_typed()
        self.rename()
