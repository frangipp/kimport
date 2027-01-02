"""Third step of the window: make the pending imports follow the standard.

On the left, the pending imports of the active library. On the right, the selected component
before and after. Below, by order of importance: in red, the pins that do not match the pads, then
what to check, then the main changes. The other fixes are listed on request. Untick a fix to leave
that point as it came; one line stands for all the items that get the same fix.
The names are typed over the drawings. When the import has several footprints, the one of the
symbol and the ones to import are chosen on the right of the fixes.
"Settings…" shows the configuration of the library in a panel over the page
(``standard_panel``). Nothing is written before "Apply" in the Review step.

The page reads the session and calls the window (set_fixes, rename_item, link_footprint,
leave_out, draw_item, draw_model, model_opener).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, List, Optional

import wx

from kimport.app.session import Session
from kimport.importing import pinout
from kimport.importing.review import StagedImport
from kimport.standard import engine as standardize
from kimport.standard.rules import BY_ID
from window.controls.cover import Cover
from window.controls.drawings import SvgView
from window.controls.sorting import ColumnSort
from window.controls.theme import Dark, dress, set_enabled
from window.controls.widgets import DropDown, LogView, ScrolledPage
from window.pages.standard_panel import StandardPanel

if TYPE_CHECKING:
    from window.main_window import MainFrame

WELL_PLACED = "well placed"  # the note of a 3D model that is fine
LISTED = 30                 # footprints with a check box, the others are only counted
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
        self.picked = {"symbol": 0, "footprint": 0}    # which one is shown, if several
        self.all_fixes = False                     # the list shows the minor fixes too
        self.main = main = wx.Panel(self)
        self.cover = Cover(self, self.close_settings)
        self.settings = StandardPanel(self.cover, session, window, self.close_settings)
        self.cover.hold(self.settings)

        v = wx.BoxSizer(wx.VERTICAL)
        h = wx.BoxSizer(wx.HORIZONTAL)
        left = wx.BoxSizer(wx.VERTICAL)
        self.list = wx.ListCtrl(main, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self.list.InsertColumn(0, "Component", width=self.FromDIP(160))
        self.list.InsertColumn(1, "Fixes", width=self.FromDIP(150))
        self.list.SetMinSize(self.FromDIP(wx.Size(280, 110)))
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_select)
        self.sorter = ColumnSort(self.list, lambda: self.refresh())
        left.Add(self.list, 1, wx.EXPAND | wx.BOTTOM, 10)
        self.standard = wx.StaticText(main, label="", style=wx.ST_ELLIPSIZE_END)
        left.Add(self.standard, 0, wx.EXPAND | wx.BOTTOM, 6)
        self.settings_btn = wx.Button(main, label="Settings…")
        self.settings_btn.SetToolTip("The rules and their values: pin length, line widths, "
                                     "rounded pads…")
        self.settings_btn.Bind(wx.EVT_BUTTON, lambda e: self.open_settings())
        left.Add(self.settings_btn, 0, wx.EXPAND)
        h.Add(left, 0, wx.EXPAND | wx.RIGHT, 12)

        right = wx.BoxSizer(wx.VERTICAL)
        self.title = wx.StaticText(main, label="")
        self.title.SetFont(self.title.GetFont().Bold().Larger())
        right.Add(self.title, 0, wx.BOTTOM, 6)
        grid = wx.FlexGridSizer(cols=3, vgap=6, hgap=8)
        self.views, self.names, self.pickers = {}, {}, {}
        for i, (kind, name, _) in enumerate(KINDS):
            grid.AddGrowableCol(i, 1)
            grid.Add(self._name_field(kind, KIND_TITLE[kind]), 1, wx.EXPAND)
        for i, (original, label) in enumerate(((True, "before"), (False, "after"))):
            grid.AddGrowableRow(i + 1, 1)
            for kind, name, card in KINDS:
                view = SvgView(main, f"{name}, {label}", size=(150, 110), card=card)
                self.views[kind, original] = view
                grid.Add(view, 1, wx.EXPAND)
        right.Add(grid, 3, wx.EXPAND)
        self.fixes = ScrolledPage(main)
        self.fixes.SetSizer(wx.BoxSizer(wx.VERTICAL))
        self.fixes.SetMinSize(self.FromDIP(wx.Size(300, 150)))
        right.Add(self.fixes, 2, wx.EXPAND | wx.TOP, 8)
        h.Add(right, 1, wx.EXPAND)
        v.Add(h, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        nxt = wx.Button(main, label="Next: Review  →")
        nxt.Bind(wx.EVT_BUTTON, lambda e: on_next())
        row.Add(nxt, 0)
        v.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.log = LogView(main)
        self.log.SetMinSize(self.FromDIP(wx.Size(-1, 60)))
        v.Add(self.log, 0, wx.EXPAND | wx.ALL, 8)
        main.SetSizer(v)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(main, 1, wx.EXPAND)
        outer.Add(self.cover, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.say("")

    def _name_field(self, kind: str, title: str) -> wx.Sizer:
        """The name of an item, that the user can change. A list before it, to choose the item
        when the import has several."""
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self.main, label=title), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        if kind in self.picked:
            picker = self.pickers[kind] = DropDown(self.main)
            picker.SetToolTip(f"This import has several {kind}s: the one to show")
            picker.Bind(wx.EVT_CHOICE, lambda e: self._pick(kind, picker.GetSelection()))
            picker.Hide()
            row.Add(picker, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        field = self.names[kind] = wx.TextCtrl(self.main, style=wx.TE_PROCESS_ENTER,
                                               size=self.FromDIP(wx.Size(60, -1)))
        field.SetToolTip("Name in the library. The links between the symbol, the footprint and "
                         "the 3D model follow it.")
        field.Bind(wx.EVT_TEXT_ENTER, lambda e: self._rename(kind))
        field.Bind(wx.EVT_KILL_FOCUS, lambda e: (e.Skip(), self._rename(kind)))
        row.Add(field, 1, wx.ALIGN_CENTER_VERTICAL)
        return row

    def say(self, text: str) -> None:
        self.log.SetValue(text)
        self.log.Show(bool(text))            # leaves its room to the list of fixes
        self.main.Layout()

    # ----------------------------------------------------------- settings
    def open_settings(self) -> None:
        self.settings.refresh()
        self.cover.take(self)
        self._swap(True)
        self.settings.SetFocus()

    def close_settings(self) -> None:
        if self.cover.IsShown():
            self.settings.finish()
            self._swap(False)
            self.refresh()

    def _swap(self, settings: bool) -> None:
        self.cover.Show(settings)
        self.main.Show(not settings)
        self.Layout()

    # ----------------------------------------------------------- display
    def selected(self) -> Optional[StagedImport]:
        return next((s for s in self.staged if s.id == self.shown), None)

    def refresh(self) -> None:
        """Redraw everything from the session. Keeps the component shown if it is still
        there, or shows the first one."""
        self.staged = self.sorter.sort(self.session.to_standardize(), self._texts)
        before = self.shown
        if self.selected() is None:
            self.shown = self.staged[0].id if self.staged else None
        name = self.session.standard_name()
        self.standard.SetLabel(f"Configuration: {name}")
        self.standard.SetToolTip(f"{self.session.active_name()} follows \"{name}\"")
        if self.cover.IsShown():
            self.settings.refresh()
        self._fill_list()
        self._show(changed=self.shown != before)

    @staticmethod
    def _texts(s: StagedImport):
        """The two columns of a pending import."""
        fixes = s.plan.standard.fixes
        done = sum(f.applied for f in fixes)
        doubts = (sum(not f.applied and not f.sure for f in fixes)
                  + len(pinout.without_footprint(s.plan)))
        if pinout.check(s.plan):                   # the rest matters less, and room is scarce
            text = "✗ pins"
        else:
            text = f"{done} applied" if fixes or doubts else "nothing to fix"
        return s.reference or s.archive, text + (f", {doubts} ?" if doubts else "")

    @staticmethod
    def _warnings(s: StagedImport) -> List[str]:
        """What to check that is not a fix."""
        notes = dict.fromkeys(s.plan.standard.notes)   # once for a model of several footprints
        return ([f"{name}: footprint to choose" for name in pinout.without_footprint(s.plan)]
                + [n for n in notes if WELL_PLACED not in n])

    def _fill_list(self) -> None:
        self.list.Freeze()
        try:
            self.list.DeleteAllItems()
            for i, s in enumerate(self.staged):
                name, fixes = self._texts(s)
                self.list.InsertItem(i, name)
                self.list.SetItem(i, 1, fixes)
                if fixes.startswith("✗"):
                    self.list.SetItemTextColour(i, Dark.ALERT)
                elif self._warnings(s) or any(f.doubtful for f in s.plan.standard.fixes):
                    self.list.SetItemTextColour(i, Dark.WARN)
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
        if changed:
            self.picked = dict.fromkeys(self.picked, 0)
            self._follow_link(s)
        self._show_names(s, changed)
        self._draw(s, changed)
        self._list_fixes(s, changed)
        self.main.Layout()

    # ----------------------------------------------------------- names
    def _item(self, s: Optional[StagedImport], kind: str):
        """What a column shows: a symbol, or a footprint."""
        if s is None:
            return None
        key = "symbol" if kind == "symbol" else "footprint"
        items = s.plan.symbols if key == "symbol" else s.plan.footprints
        return items[min(self.picked[key], len(items) - 1)] if items else None

    def _follow_link(self, s: Optional[StagedImport]) -> None:
        """Show the footprint of the symbol shown, if it has one."""
        symbol = self._item(s, "symbol")
        linked = s.plan.footprint_of(symbol) if symbol is not None else None
        if linked is not None:
            self.picked["footprint"] = next(i for i, f in enumerate(s.plan.footprints)
                                            if f is linked)

    def _pick(self, kind: str, index: int) -> None:
        self.picked[kind] = index
        s = self.selected()
        if kind == "symbol":
            self._follow_link(s)
            self._list_fixes(s, changed=False)     # the choice of its footprint
        self._show_names(s, changed=True)
        self._draw(s, changed=True)
        self.main.Layout()

    def _show_names(self, s: Optional[StagedImport], changed: bool) -> None:
        for kind, field in self.names.items():
            item = self._item(s, kind)
            name = standardize.name_of(kind, item) if item is not None else ""
            if field.GetValue() != name and (changed or not field.HasFocus()):
                field.ChangeValue(name)
            set_enabled(field, bool(name))
        for kind, picker in self.pickers.items():
            items = [] if s is None else s.plan.symbols if kind == "symbol" else s.plan.footprints
            picker.Show(len(items) > 1)
            if len(items) > 1:
                picker.SetItems([f"{i} of {len(items)}: {x.name}" for i, x in enumerate(items, 1)])
                picker.SetSelection(self.picked[kind])
                label = f"{self.picked[kind] + 1}/{len(items)}{DropDown.ARROW}"
                picker.SetLabel(label)         # the names are in the list only: they are long
                picker.SetMinSize((picker.GetTextExtent(label).width + self.FromDIP(24), -1))

    def _rename(self, kind: str) -> None:
        s, field = self.selected(), self.names[kind]
        item = self._item(s, kind)
        if item is None or not field.IsEnabled():
            return
        error = self.window.rename_item(s, kind, item, field.GetValue())
        if error:
            self.say(f"Not renamed: {error}")
            field.ChangeValue(standardize.name_of(kind, item))

    def _draw(self, s: Optional[StagedImport], changed: bool) -> None:
        for (kind, original), view in self.views.items():
            item = self._item(s, kind)
            if kind == "model":
                view.on_click = self.window.model_opener(s, item, original, view)
            if changed or s is None:
                view.set_svg(None, "")
            elif original:
                continue                           # never changes for a component
            if s is None:
                continue
            if item is None:
                view.set_svg(None, "none in the archive")
            elif kind == "model":
                self.window.draw_model(s.plan, item, original, view)
            else:
                self.window.draw_item(s.plan, kind, item, original, view)
        if self.views["model", False].on_click is not None:
            self.window.prepare_model(s.plan, self._item(s, "model"))

    def _list_fixes(self, s: Optional[StagedImport], changed: bool) -> None:
        """What to look at first, then the rest on request."""
        panel = self.fixes
        scroll = 0 if changed else panel.GetViewStart()[1]
        panel.Freeze()
        try:
            panel.DestroyChildren()
            panel.GetSizer().Clear()
            if s is not None:
                self._fill(s)
            dress(panel)
            panel.Layout()
            panel.FitInside()
            panel.Scroll(0, scroll)
        finally:
            panel.Thaw()

    def _fill(self, s: StagedImport) -> None:
        """What was found and changed, and on its right the choices, if there are some."""
        width = self.fixes.GetClientSize().width
        columns = wx.BoxSizer(wx.HORIZONTAL)
        self.fixes.GetSizer().Add(columns, 0, wx.EXPAND)
        side = max(self.FromDIP(200), width // 3) if len(s.plan.footprints) > 1 else 0
        self.width = max(self.FromDIP(300), width - side - self.FromDIP(20))
        self.column = wx.BoxSizer(wx.VERTICAL)
        columns.Add(self.column, 1, wx.RIGHT, self.FromDIP(12) if side else 0)
        self._fill_fixes(s)
        if side:
            self.width = side - self.FromDIP(8)
            self.column = wx.BoxSizer(wx.VERTICAL)
            self.column.SetMinSize((side, -1))
            columns.Add(self.column, 0)
            self._fill_footprints(s)

    def _fill_fixes(self, s: StagedImport) -> None:
        errors = pinout.errors(s.plan)
        if errors:                                 # first: nothing matters more
            self._head(pinout.TITLE, Dark.ALERT)
            for text in errors:
                self._text(text, Dark.ALERT, 6)
        state = s.plan.standard
        check, main, others = [], [], []           # lists of fixes that share a line
        for same in self._lines(s):
            fix = same[0]
            (check if fix.doubtful else main if BY_ID[fix.rule].major
             else others).append(same)
        good = [n for n in dict.fromkeys(state.notes) if WELL_PLACED in n]
        warnings = self._warnings(s)
        if check or warnings:
            self._head("To check", Dark.WARN)
            for note in warnings:
                self._text("! " + note, Dark.WARN, 6)
            for same in check:
                self._fix_line(s, same)
        if main:
            self._head("Main changes")
            for same in main:
                self._fix_line(s, same)
        if others:
            names = ", ".join(dict.fromkeys(BY_ID[same[0].rule].label for same in others))
            count = f"{len(others)} other change" + ("s" if len(others) > 1 else "")
            if not (check or warnings or main):
                self._head("Small changes only")
            toggle = wx.Button(self.fixes, label=f"{'Hide' if self.all_fixes else 'Show'} {count}")
            toggle.Bind(wx.EVT_BUTTON, lambda e: wx.CallAfter(self._toggle_others))
            self.column.Add(toggle, 0, wx.TOP, 10)
            if self.all_fixes:
                for same in others:
                    self._fix_line(s, same)
            else:
                self._text(names, Dark.MUTED, 4)
        for note in good:
            self._text("✓ " + note, Dark.OK, 6)
        if not state.fixes:
            self._text("Nothing to fix: this component already follows the standard.", Dark.OK, 6)

    def _lines(self, s: StagedImport) -> List[List[standardize.Fix]]:
        """The fixes, together when several items get the same one. The footprint of the symbol
        shown comes before the others."""
        symbol = self._item(s, "symbol")
        first = s.plan.footprint_of(symbol) if symbol is not None else None
        lines: dict = {}
        for fix in sorted(s.plan.standard.fixes, key=lambda f: (
                f.kind != "symbol" and first is not None and f.item != first.name)):
            lines.setdefault((fix.kind, fix.rule, fix.part, fix.text, fix.note, fix.sure,
                              self._ticked(s, fix)), []).append(fix)
        return list(lines.values())

    @staticmethod
    def _ticked(s: StagedImport, fix: standardize.Fix) -> bool:
        return s.plan.standard.ticked(fix)

    # ----------------------------------------------------------- several footprints
    def _fill_footprints(self, s: StagedImport) -> None:
        """The footprint of the symbol shown, and which of the others are imported too."""
        plan, symbol = s.plan, self._item(s, "symbol")
        self._head("Footprints")
        linked = plan.footprint_of(symbol) if symbol is not None else None
        if symbol is not None:
            self._text(f"{symbol.name} uses:", Dark.MUTED, 0)
            choice = DropDown(self.fixes, [self._describe(s, f) for f in plan.footprints])
            choice.SetToolTip("The footprint that KiCad gives to this symbol. It is always "
                              "imported.")
            if linked is not None:
                choice.SetSelection(next(i for i, f in enumerate(plan.footprints) if f is linked))
            name = self._describe(s, linked) if linked is not None else "choose…"
            choice.SetLabel(self._cut(name, self.FromDIP(40)) + DropDown.ARROW)
            choice.SetMinSize((self.width, -1))        # not wider for a long name in the list
            choice.Bind(wx.EVT_CHOICE, lambda e: wx.CallAfter(
                self._link, s, symbol, choice.GetSelection()))
            self.column.Add(choice, 0, wx.TOP, 4)
        used = plan.linked()
        free = [f for f in plan.footprints if all(f is not x for x in used)]
        if free:
            self._text("Import too:" if used else "Import:", Dark.MUTED, 0)
        for f in free[:LISTED]:
            name = self._describe(s, f)
            box = wx.CheckBox(self.fixes,
                              label=self._cut(name, self.FromDIP(30)).replace("&", "&&"))
            box.SetValue(not f.left_out)
            box.SetToolTip(f"{name}\nUntick a footprint that you do not need. You can choose any "
                           "imported footprint later in KiCad.")
            box.SetForegroundColour(Dark.FG)
            box.Bind(wx.EVT_CHECKBOX, lambda e, f=f: self._leave_out(s, f, not e.IsChecked()))
            self.column.Add(box, 0, wx.TOP, 4)
        if len(free) > LISTED:
            self._text(f"and {len(free) - LISTED} more", Dark.MUTED, 0)

    def _cut(self, text: str, margin: int) -> str:
        """A text without its middle, when it is too long for the column."""
        return wx.Control.Ellipsize(text, wx.ClientDC(self.fixes), wx.ELLIPSIZE_MIDDLE,
                                    self.width - margin, wx.ELLIPSIZE_FLAGS_NONE)

    @staticmethod
    def _describe(s: StagedImport, footprint) -> str:
        sizes = s.plan.pad_sizes(footprint)
        return footprint.name + (f"  ({sizes})" if sizes else "")

    def _link(self, s: StagedImport, symbol, index: int) -> None:
        self._pick("footprint", index)             # shown at once, its fixes follow
        self.window.link_footprint(s, symbol, s.plan.footprints[index])

    def _leave_out(self, s: StagedImport, footprint, out: bool) -> None:
        self.window.leave_out(s, footprint, out)

    def _toggle_others(self) -> None:
        self.all_fixes = not self.all_fixes
        self._list_fixes(self.selected(), changed=False)

    def _head(self, text: str, colour: wx.Colour = Dark.FG) -> None:
        head = wx.StaticText(self.fixes, label=text)
        head.SetFont(head.GetFont().Bold())
        head.SetForegroundColour(colour)
        self.column.Add(head, 0, wx.TOP, 8)

    def _text(self, text: str, colour: wx.Colour, indent: int) -> None:
        line = wx.StaticText(self.fixes, label=text.replace("&", "&&"))
        line.SetForegroundColour(colour)
        line.Wrap(self.width - self.FromDIP(indent))
        row = wx.BoxSizer(wx.VERTICAL)
        row.Add(line, 0, wx.LEFT, self.FromDIP(indent))
        self.column.Add(row, 0, wx.TOP, 3)

    def _fix_line(self, s: StagedImport, same: List[standardize.Fix]) -> None:
        fix = same[0]
        rule = BY_ID[fix.rule]
        label = f"{KIND_TITLE[fix.kind]}: {rule.label.lower() if fix.kind != 'model' else 'position'}"
        if fix.part:
            label += f", {fix.part}"
        names = ", ".join(f.item for f in same)
        room = self.FromDIP(40)                    # for the margin and the check box
        if len(s.plan.items) > 2:                  # several symbols or footprints
            named = f"{label}  ({names})"
            if len(same) > 2 or len(same) > 1 and self._cut(named, room) != named:
                named = (f"{label}  ({len(same)} "
                         f"{'symbols' if fix.kind == 'symbol' else 'footprints'})")
            label = self._cut(named, room)
        box = wx.CheckBox(self.fixes, label=label.replace("&", "&&"))
        box.SetValue(self._ticked(s, fix))
        box.SetToolTip(rule.help + (f"\n{names}" if len(s.plan.items) > 2 else ""))
        box.SetForegroundColour(Dark.WARN if fix.doubtful else Dark.FG)
        box.Bind(wx.EVT_CHECKBOX, lambda e: self.window.set_fixes(s, same, e.IsChecked()))
        self.column.Add(box, 0, wx.LEFT | wx.TOP, 6)
        if fix.note:
            self._text(f"⚠ {fix.note}", Dark.WARN, 24)
        self._text(fix.text, Dark.MUTED, 24)
