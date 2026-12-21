"""Third step of the window: make the pending imports follow the standard.

On the left, the pending imports of the active library, and the rules this library uses. On
the right, the selected component before and after, with one line per fix: untick a fix to
leave that point as it came. Nothing is written before "Apply" in the Review step.

The page reads the session and calls the window (set_rule, set_fix, draw_item, draw_model).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, List, Optional

import wx

from kimport import standardize
from kimport.review import StagedImport
from kimport.session import Session
from drawings import SvgView
from theme import THEME, Dark
from widgets import LogView

if TYPE_CHECKING:
    from main_window import MainFrame

PAPER, BOARD = wx.Colour(236, 236, 232), wx.Colour(0, 0, 0)   # like in KiCad
KINDS = (("symbol", "Symbol", PAPER), ("footprint", "Footprint", BOARD),
         ("model", "3D model, from above", BOARD))
KIND_TITLE = {"symbol": "Symbol", "footprint": "Footprint", "model": "3D model"}


class StandardizePage(wx.Panel):
    def __init__(self, parent, session: Session, window: "MainFrame",
                 on_next: Callable[[], None]):
        super().__init__(parent)
        self.session, self.window = session, window
        self.staged: List[StagedImport] = []
        self.shown: Optional[int] = None           # id of the component on the right
        self.drawn: object = None                  # its state when it was last drawn
        v = wx.BoxSizer(wx.VERTICAL)
        h = wx.BoxSizer(wx.HORIZONTAL)

        left = wx.BoxSizer(wx.VERTICAL)
        self.list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self.list.InsertColumn(0, "Component", width=self.FromDIP(170))
        self.list.InsertColumn(1, "Fixes", width=self.FromDIP(110))
        self.list.SetMinSize(self.FromDIP(wx.Size(290, 110)))
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_select)
        left.Add(self.list, 1, wx.EXPAND | wx.BOTTOM, 10)
        self.rules_title = wx.StaticText(self, label="Rules")
        self.rules_title.SetFont(self.rules_title.GetFont().Bold())
        left.Add(self.rules_title, 0, wx.BOTTOM, 4)
        self.rules = {}
        for rule in standardize.RULES:
            box = wx.CheckBox(self, label=rule.label)
            box.SetToolTip(rule.help)
            box.Bind(wx.EVT_CHECKBOX, lambda e, r=rule.id: window.set_rule(r, e.IsChecked()))
            self.rules[rule.id] = box
            option = rule.id == standardize.KEEP_REFERENCES     # part of the rule above it
            line = wx.BoxSizer(wx.HORIZONTAL)
            line.AddSpacer(self.FromDIP(20) if option else 0)
            line.Add(box, 0)
            left.Add(line, 0, wx.TOP, self.FromDIP(4))
        h.Add(left, 0, wx.EXPAND | wx.RIGHT, 12)

        right = wx.BoxSizer(wx.VERTICAL)
        self.title = wx.StaticText(self, label="")
        self.title.SetFont(self.title.GetFont().Bold().Larger())
        right.Add(self.title, 0, wx.BOTTOM, 6)
        grid = wx.FlexGridSizer(cols=3, vgap=6, hgap=8)
        self.views = {}
        for i in range(3):
            grid.AddGrowableCol(i, 1)
        for i, (original, label) in enumerate(((True, "before"), (False, "after"))):
            grid.AddGrowableRow(i, 1)
            for kind, name, card in KINDS:
                view = SvgView(self, f"{name}, {label}", size=(150, 110), card=card)
                self.views[kind, original] = view
                grid.Add(view, 1, wx.EXPAND)
        right.Add(grid, 3, wx.EXPAND)
        self.fixes = wx.ScrolledWindow(self)
        self.fixes.SetScrollRate(0, self.FromDIP(12))
        self.fixes.SetSizer(wx.BoxSizer(wx.VERTICAL))
        self.fixes.SetMinSize(self.FromDIP(wx.Size(300, 150)))
        right.Add(self.fixes, 2, wx.EXPAND | wx.TOP, 8)
        h.Add(right, 1, wx.EXPAND)
        v.Add(h, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        nxt = wx.Button(self, label="Next: Review  →")
        nxt.Bind(wx.EVT_BUTTON, lambda e: on_next())
        row.Add(nxt, 0)
        v.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.log = LogView(self)
        self.log.SetMinSize(self.FromDIP(wx.Size(-1, 60)))
        v.Add(self.log, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(v)
        self.say("")

    def say(self, text: str) -> None:
        self.log.SetValue(text)
        self.log.Show(bool(text))            # leaves its room to the list of fixes
        self.Layout()

    # ----------------------------------------------------------- display
    def selected(self) -> Optional[StagedImport]:
        return next((s for s in self.staged if s.id == self.shown), None)

    def refresh(self) -> None:
        """Redraw everything from the session. Keeps the component shown if it is still
        there, or shows the first one."""
        self.staged = self.session.staged()
        before = self.shown
        if self.selected() is None:
            self.shown = self.staged[0].id if self.staged else None
        self.rules_title.SetLabel(f"Rules of {self.session.active_name() or 'the library'}")
        on = self.session.rules()
        for rule, box in self.rules.items():
            box.SetValue(on[rule])
        self.rules[standardize.KEEP_REFERENCES].Enable(on["fields"])
        self._fill_list()
        self._show(changed=self.shown != before)

    def _fill_list(self) -> None:
        self.list.Freeze()
        try:
            self.list.DeleteAllItems()
            for i, s in enumerate(self.staged):
                fixes = s.plan.standard.fixes
                done = sum(f.applied for f in fixes)
                doubts = sum(not f.applied and not f.sure for f in fixes)
                self.list.InsertItem(i, s.reference or s.archive)
                self.list.SetItem(i, 1, f"{done} applied" + (f", {doubts} ?" if doubts else "")
                                  if fixes else "nothing to fix")
                if s.id == self.shown:
                    self.list.Select(i)
            for row in self.session.preparing():           # shown here as soon as it is ready
                i = self.list.GetItemCount()
                self.list.InsertItem(i, row.reference or row.archive)
                self.list.SetItem(i, 1, "preparing…")
                self.list.SetItemTextColour(i, Dark.MUTED)
        finally:
            self.list.Thaw()

    def on_select(self, evt):
        i = evt.GetIndex()
        if i < len(self.staged) and self.staged[i].id != self.shown:
            self.shown = self.staged[i].id
            self._show(changed=True)

    def _show(self, changed: bool) -> None:
        """The selected component. ``changed``: it is not the one that was shown."""
        s = self.selected()
        if s is not None:
            title = s.reference or s.archive
        elif self.session.preparing():
            title = "Preparing the import…"
        else:
            title = "Nothing to standardize: import components in step 2"
        self.title.SetLabel(title)
        state = (s.id, s.plan.standard.revision) if s is not None else None
        if state is not None and state == self.drawn:
            return                             # another component has just arrived
        self.drawn = state
        self._draw(s, changed)
        self._list_fixes(s, changed)
        self.Layout()

    def _draw(self, s: Optional[StagedImport], changed: bool) -> None:
        for (kind, original), view in self.views.items():
            if changed or s is None:
                view.set_svg(None, "")
            elif original:
                continue                           # never changes for a component
            if s is None:
                continue
            items = s.plan.symbols if kind == "symbol" else s.plan.footprints
            if not items:
                view.set_svg(None, "none in the archive")
            elif kind == "model":
                self.window.draw_model(s.plan, items[0], original, view)
            else:
                self.window.draw_item(s.plan, kind, items[0], original, view)

    def _list_fixes(self, s: Optional[StagedImport], changed: bool) -> None:
        panel = self.fixes
        scroll = 0 if changed else panel.GetViewStart()[1]
        panel.Freeze()
        try:
            panel.DestroyChildren()
            sizer = panel.GetSizer()
            sizer.Clear()
            state = s.plan.standard if s else None
            kind, several = "", len(s.plan.items) > 2 if s else False
            for fix in state.fixes if state else []:
                if fix.kind != kind:
                    kind = fix.kind
                    head = wx.StaticText(panel, label=KIND_TITLE[kind])
                    head.SetFont(head.GetFont().Bold())
                    head.SetForegroundColour(Dark.FG)
                    sizer.Add(head, 0, wx.TOP, 6)
                rule = standardize.BY_ID[fix.rule]
                label = rule.label + (f": {fix.part}" if fix.part else "")
                box = wx.CheckBox(panel, label=label + (f"  ({fix.item})" if several else ""))
                box.SetValue(state.choices.get(fix.key, fix.sure))
                box.SetToolTip(rule.help)
                box.SetForegroundColour(Dark.FG if fix.sure and not fix.note else Dark.WARN)
                box.Bind(wx.EVT_CHECKBOX, lambda e, f=fix: self.window.set_fix(s, f, e.IsChecked()))
                sizer.Add(box, 0, wx.LEFT | wx.TOP, 4)
                text = wx.StaticText(panel, label=fix.text.replace("&", "&&")
                                     + (f"\n⚠ {fix.note}" if fix.note else ""))
                text.SetForegroundColour(Dark.MUTED)
                text.Wrap(max(self.FromDIP(300), panel.GetClientSize().width - self.FromDIP(50)))
                sizer.Add(text, 0, wx.LEFT, self.FromDIP(24))
            for note in state.notes if state else []:
                text = wx.StaticText(panel, label="✓ " + note if "well placed" in note
                                     else "! " + note)
                text.SetForegroundColour(Dark.OK if "well placed" in note else Dark.WARN)
                text.Wrap(max(self.FromDIP(300), panel.GetClientSize().width - self.FromDIP(30)))
                sizer.Add(text, 0, wx.LEFT | wx.TOP, 6)
            if not THEME["native"]:                # built after the theme was applied
                panel.SetBackgroundColour(Dark.BG)
                for child in panel.GetChildren():
                    child.SetBackgroundColour(Dark.BG)
            panel.Layout()
            panel.FitInside()
            panel.Scroll(0, scroll)
        finally:
            panel.Thaw()
