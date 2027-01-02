"""Last step of the window: review the pending changes, then apply them.

The tree shows the whole active library as it will be: staged imports at the
top, then every component (imported with kimport, or added outside kimport,
marked by a small hollow circle). Colours and labels tell what will happen to
each symbol, footprint and 3D model. The panel on the right shows the selected
component: a small drawing of it, the choice for each conflict, and the parts
to remove. Nothing is written before "Apply".

"History…" shows the versions of the library (``history_panel``) in place of the tree.

The page reads the session, changes the marks and choices of the change set itself, then
calls ``window.refresh``. It calls the window for the rest (unstage,
discard_changes, apply_changes, request_preview).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Dict, List, Optional

import wx

from kimport.app.session import Session
from kimport.importing import pinout, review
from kimport.importing.review import Group, Part
from window.controls.dialogs import ask
from window.controls.drawings import SvgView, tree_icons
from window.controls.theme import Dark, dress, set_enabled
from window.controls.widgets import DropDown, LogView, ScrolledPage
from window.pages.history_panel import HistoryPanel, contents

if TYPE_CHECKING:
    from window.main_window import MainFrame

ICON_KIMPORT, ICON_MANUAL, ICON_STAGED, ICON_SYMBOL, ICON_FOOTPRINT, ICON_MODEL = range(6)
KIND_ICON = {"symbol": ICON_SYMBOL, "footprint": ICON_FOOTPRINT, "model": ICON_MODEL}
KIND_LABEL = {"symbol": "Symbol", "footprint": "Footprint", "model": "3D model"}
ORIGIN_ICON = {review.KIMPORT: ICON_KIMPORT, review.MANUAL: ICON_MANUAL,
               review.STAGED: ICON_STAGED}
ORIGIN_LABEL = {review.KIMPORT: "Imported with kimport",
                review.MANUAL: "Added outside kimport",
                review.STAGED: "New import, not written yet"}
CHANGE_LABEL = {
    review.ADD: "+ new",
    review.RENAME: "+ new, renamed",
    review.REPLACE: "↻ replaces the existing one",
    review.REPLACED: "↻ will be replaced",
    review.CONFLICT: "⚠ conflict: choose what to do",
    review.REMOVE: "− will be removed",
    review.IN_USE: "kept",
    review.KEEP: "= existing one kept",
    review.IDENTICAL: "= already there",
    review.MISSING: "⚠ missing: removed outside kimport",
    review.UNCHANGED: "",
}
GROUP_LABEL = {
    review.ADD: "+ new",
    review.CONFLICT: "⚠ conflict",
    review.IDENTICAL: "= nothing new",
    review.REMOVE: "− removal",
    review.REPLACED: "↻ partly replaced",
    review.MISSING: "⚠ incomplete",
    review.UNCHANGED: "",
}
CHOICES = (("replace", "Replace the existing one"),
           ("rename", "Keep both (rename the new one)"),
           ("skip", "Keep the existing one"))
# Totals shown at the top: (change, label, colour key).
TOTALS = ((review.ADD, "+", "new {}"), (review.RENAME, "+", "new {}, renamed"),
          (review.REPLACE, "↻", "replaced {}"), (review.REMOVE, "−", "removed {}"))
KIND_PLURAL = {"symbol": "symbol", "footprint": "footprint", "model": "3D model"}


class ReviewPage(wx.Panel):
    def __init__(self, parent, session: Session, window: "MainFrame"):
        super().__init__(parent)
        self.session, self.window = session, window
        self.groups: List[Group] = []
        self.by_key: Dict[str, Group] = {}
        self.expanded: set = set()
        self.seen: set = set()
        self.shown_key: Optional[str] = None
        self.rows: Optional[list] = None       # what the tree shows
        self.chips: Optional[list] = None      # what the totals show
        self.filling = False
        outer = wx.BoxSizer(wx.VERTICAL)
        self.history_panel = HistoryPanel(self, session, window, self.close_history)
        self.history_panel.Hide()
        outer.Add(self.history_panel, 4, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.main = v = wx.BoxSizer(wx.VERTICAL)       # hidden while the history is shown

        # Totals, as coloured chips.
        self.totals = wx.WrapSizer(wx.HORIZONTAL)
        v.Add(self.totals, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.others = wx.StaticText(self, label="")
        self.others.SetForegroundColour(Dark.MUTED)
        v.Add(self.others, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.outside = wx.StaticText(self, label="", style=wx.ST_ELLIPSIZE_END)
        self.outside.SetForegroundColour(Dark.WARN)
        self.outside.Hide()
        v.Add(self.outside, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        filters = wx.BoxSizer(wx.HORIZONTAL)
        self.search = wx.SearchCtrl(self)
        self.search.SetDescriptiveText("Filter: component, symbol, footprint, 3D model…")
        self.search.ShowCancelButton(True)
        self.search.Bind(wx.EVT_TEXT, lambda e: self._filter())
        self.search.Bind(wx.EVT_SEARCHCTRL_CANCEL_BTN, lambda e: self.search.SetValue(""))
        filters.Add(self.search, 1, wx.RIGHT, 6)
        filters.Add(wx.StaticText(self, label="Show:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.mode = DropDown(self, choices=[review.FILTER_LABELS[f] for f in review.FILTERS])
        self.mode.SetSelection(0)
        self.mode.Bind(wx.EVT_CHOICE, lambda e: self._filter())
        filters.Add(self.mode, 0)
        v.Add(filters, 0, wx.EXPAND | wx.ALL, 8)

        self.split = wx.SplitterWindow(self, style=wx.SP_LIVE_UPDATE | wx.SP_3DSASH)
        self.split.SetMinimumPaneSize(self.FromDIP(220))
        self.tree = wx.TreeCtrl(self.split, style=wx.TR_HAS_BUTTONS | wx.TR_HIDE_ROOT
                                | wx.TR_MULTIPLE | wx.TR_LINES_AT_ROOT | wx.TR_NO_LINES)
        self.icons = tree_icons(self)
        self.tree.SetImageList(self.icons)
        self.tree.Bind(wx.EVT_TREE_SEL_CHANGED, self.on_tree_select)
        self.tree.Bind(wx.EVT_KEY_DOWN, self.on_tree_key)
        self.tree.Bind(wx.EVT_TREE_ITEM_EXPANDED, lambda e: self._track(e, True))
        self.tree.Bind(wx.EVT_TREE_ITEM_COLLAPSED, lambda e: self._track(e, False))
        self.tree.Bind(wx.EVT_TREE_ITEM_MENU, self.on_tree_menu)
        self.inspector = ScrolledPage(self.split)
        self.inspector.SetSizer(wx.BoxSizer(wx.VERTICAL))
        self.split.SplitVertically(self.tree, self.inspector, -self.FromDIP(450))
        self.split.SetSashGravity(1.0)   # the tree takes the extra room
        v.Add(self.split, 3, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.remove_btn = wx.Button(self, label="Remove selected")
        self.remove_btn.SetToolTip("Mark the selected components for removal (Del). Their "
                                   "symbol, footprint and 3D model are all ticked: untick "
                                   "the ones to keep on the right.")
        self.remove_btn.Bind(wx.EVT_BUTTON, lambda e: self.remove_selected())
        self.resolve_btn = wx.Button(self, label="Resolve all conflicts ▾")
        self.resolve_btn.Bind(wx.EVT_BUTTON, self.on_resolve_menu)
        self.discard_btn = wx.Button(self, label="Discard changes")
        self.discard_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_discard())
        self.history_btn = wx.Button(self, label="History…")
        self.history_btn.SetToolTip("See every change of the library, undo one, or go back to a "
                                    "version")
        self.history_btn.Bind(wx.EVT_BUTTON, lambda e: self.open_history())
        self.apply_btn = wx.Button(self, label="Apply changes")
        self.apply_btn.Bind(wx.EVT_BUTTON, lambda e: self.window.apply_changes())
        for b in (self.remove_btn, self.resolve_btn, self.discard_btn, self.history_btn):
            row.Add(b, 0, wx.RIGHT, 6)
        row.AddStretchSpacer()
        row.Add(self.apply_btn, 0)
        v.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        outer.Add(v, 4, wx.EXPAND)

        self.log = LogView(self)
        self.log.SetMinSize(self.FromDIP(wx.Size(-1, 90)))
        outer.Add(self.log, 1, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(outer)

    # ================================================================ state
    @property
    def lib_name(self) -> str:
        return self.session.active_name()

    @property
    def changes(self) -> review.ChangeSet:
        return self.session.changes

    def refresh(self) -> None:
        """Rebuild the tree from the library and the pending changes."""
        if self.history_panel.IsShown():
            self.history_panel.refresh()
            return                             # the rest is redrawn when the panel closes
        try:
            self.groups = self.session.review_groups()
        except (OSError, ValueError) as e:
            self.groups = []
            self.say(f"✗ Cannot read the library {self.lib_name}: {e}")
        self.by_key = {g.key: g for g in self.groups}
        self._fill_tree()
        self._fill_totals()
        self._show_outside()
        self.update_buttons()
        self.show_inspector()

    def _show_outside(self) -> None:
        """Tell what KiCad or the user changed since the last "Apply"."""
        version = self.session.outside.get(self.lib_name)
        text = (f"⚠ Changed outside kimport: {contents(version)}, kept as version "
                f"{version.number}. \"History…\" can undo it." if version else "")
        if text != self.outside.GetLabel():
            self.outside.SetLabel(text)
            self.outside.Show(bool(text))
            self.Layout()

    # ================================================================ history
    def open_history(self) -> None:
        self.history_panel.open()
        self._show_history(True)

    def close_history(self) -> None:
        if self.history_panel.IsShown():
            self._show_history(False)
            self.refresh()

    def _show_history(self, on: bool) -> None:
        """In one drawing, like the results of a search in the Import step."""
        self.Freeze()
        try:
            self.history_panel.Show(on)
            self.GetSizer().Show(self.main, not on, recursive=True)
            for text in (self.others, self.outside):
                text.Show(not on and bool(text.GetLabel()))
            self.Layout()
        finally:
            self.Thaw()
        self.Refresh()

    def show_component(self, key: str) -> None:
        """Select a component, whatever the filter was."""
        self.search.ChangeValue("")
        self.mode.SetSelection(0)
        self.filling = True
        self.tree.UnselectAll()
        self.filling = False
        self.shown_key = key
        self.window.refresh()

    def _filter(self) -> None:
        """Another filter: only the tree changes, the rest of the page would blink."""
        self._fill_tree()
        self.update_buttons()

    def say(self, text: str) -> None:
        self.log.SetValue(text)

    def clear_selection(self) -> None:
        """Show no component (another library, or the shown one may be gone)."""
        self.shown_key = None

    def _filtered(self) -> List[Group]:
        mode = review.FILTERS[max(0, self.mode.GetSelection())]
        return review.filter_groups(self.groups, self.search.GetValue(), mode)

    def _tree_rows(self) -> list:
        """Lines of the tree: key, text, icon, colour, bold, and the same for the parts."""
        rows = []
        for g in self._filtered():
            state = GROUP_LABEL.get(g.change, "")
            if g.change == review.MISSING and not g.component:
                state = "⚠ removed outside kimport"
            tag = "  ".join(filter(None, (state,
                                          "✗ pins do not match" if g.pin_errors else "",
                                          "⚠ footprint to choose" if g.unlinked else "")))
            label = g.title + (f"    {tag}" if tag else "") + (
                f"    · {g.subtitle}" if g.subtitle else "")
            change = g.change if g.change != review.IDENTICAL else review.UNCHANGED
            colour = Dark.ALERT if g.pin_errors else Dark.CHANGES.get(change, Dark.FG)
            rows.append((g.key, label, ORIGIN_ICON[g.origin], colour, g.changed,
                         [(self._part_label(p), KIND_ICON[p.kind],
                           Dark.CHANGES.get(p.change, Dark.FG)) for p in g.parts]))
        return rows or [(None, "Nothing to show" if self.groups else
                         "The library is empty. Import components in step 2.",
                         -1, Dark.FG, False, [])]

    def _fill_tree(self) -> None:
        rows = self._tree_rows()
        if rows == self.rows:          # filled again for nothing, the tree would blink
            return
        self.rows = rows
        selected = {g.key for g in self.selected_groups()} or {self.shown_key}
        self.filling = True            # the selection of the user does not change
        self.tree.Freeze()
        try:
            # Without this, Windows tells that the active line changes, wxWidgets takes it for a
            # click, and the tree takes the keyboard from the filter.
            self.tree.ClearFocusedItem()
            self.tree.DeleteAllItems()
            root = self.tree.AddRoot("")
            first = None
            for key, label, icon, colour, changed, parts in rows:
                item = self.tree.AppendItem(root, label, icon,
                                            data=("group", key) if key else None)
                self.tree.SetItemTextColour(item, colour)
                self.tree.SetItemBold(item, changed)
                for i, (text, kind, tint) in enumerate(parts):
                    child = self.tree.AppendItem(item, text, kind, data=("part", key, i))
                    self.tree.SetItemTextColour(child, tint)
                if key not in self.seen and changed:
                    self.expanded.add(key)
                self.seen.add(key)
                if key in self.expanded:
                    self.tree.Expand(item)
                if key and key in selected:
                    self.tree.SelectItem(item)
                    first = first or item
            if first is not None:
                self.tree.EnsureVisible(first)
        finally:
            self.tree.Thaw()
            self.filling = False

    @staticmethod
    def _part_label(p: Part) -> str:
        text = f"{KIND_LABEL[p.kind]}  {p.name}"
        change = CHANGE_LABEL.get(p.change, "")
        if change:
            text += f"    {change}"
        if p.note and p.change not in (review.IDENTICAL,):
            text += f" ({p.note})" if p.change != review.CONFLICT else ""
        return text

    def _fill_totals(self) -> None:
        counts = review.totals(self.groups)
        chips = []
        for change, sign, label in TOTALS:
            for kind in review.KINDS:
                n = counts.get((change, kind), 0)
                if n:
                    what = KIND_PLURAL[kind] + ("s" if n > 1 else "")
                    chips.append((f"{sign}{n} {label.format(what)}", Dark.CHANGES[change]))
        conflicts = review.unresolved(self.groups)
        if conflicts:
            chips.append((f"⚠ {conflicts} conflict{'s' if conflicts > 1 else ''} to resolve",
                          Dark.CHANGES[review.CONFLICT]))
        n = review.pin_errors(self.groups)
        if n:
            chips.append((f"✗ {n} pin mismatch{'es' if n > 1 else ''}", Dark.ALERT))
        n = review.unlinked(self.groups)
        if n:
            chips.append((f"⚠ {n} footprint{'s' if n > 1 else ''} to choose", Dark.WARN))
        preparing = self.session.preparing()
        if preparing:
            chips.append((f"Preparing {len(preparing)} import(s)…", Dark.MUTED))
        if not chips:
            chips.append(("No pending change in " + (self.lib_name or "the library"), Dark.MUTED))
        others = [f"{n} ({self.changes.count(n)})" for n in self.changes.libraries()
                  if n != self.lib_name]
        if chips + others == self.chips:       # the same texts built again would blink
            return
        self.chips = chips + others
        self.totals.Clear(delete_windows=True)
        for text, colour in chips:
            chip = wx.StaticText(self, label=f" {text} ")
            chip.SetForegroundColour(colour)
            chip.SetFont(chip.GetFont().Bold())
            self.totals.Add(chip, 0, wx.RIGHT | wx.BOTTOM, 14)
        self.others.SetLabel(
            ("Also waiting: " + ", ".join(others)
             + ". Choose that library at the top right to review it.") if others else "")
        self.others.Show(bool(others))
        self.Layout()

    def update_buttons(self) -> None:
        name = self.lib_name
        count = self.changes.count(name) if name else 0
        conflicts = review.unresolved(self.groups)
        busy = self.window.busy
        label = (f"Apply {count} change{'s' if count != 1 else ''} to {name}" if count
                 else "Apply changes")
        if label != self.apply_btn.GetLabel():
            self.apply_btn.SetLabel(label)
        set_enabled(self.apply_btn, bool(count) and not conflicts and not busy)
        self.apply_btn.SetToolTip(
            "Resolve the conflicts first" if conflicts else
            "Wait for the current task to finish" if busy else
            "Nothing to apply" if not count else "Write these changes to the library")
        set_enabled(self.resolve_btn, bool(conflicts))
        set_enabled(self.discard_btn, bool(count))
        set_enabled(self.history_btn, self.session.has_history())
        set_enabled(self.remove_btn, any(g.origin != review.STAGED and g.component
                                         and not self.changes.marked(name, g.key)
                                         for g in self.selected_groups()))
        self.Layout()

    # ================================================================ tree
    def selected_groups(self) -> List[Group]:
        out, seen = [], set()
        for item in self.tree.GetSelections():
            data = self.tree.GetItemData(item)
            if data and data[1] in self.by_key and data[1] not in seen:
                seen.add(data[1])
                out.append(self.by_key[data[1]])
        return out

    def _track(self, evt, expanded: bool) -> None:
        data = self.tree.GetItemData(evt.GetItem())
        if data and data[0] == "group":
            (self.expanded.add if expanded else self.expanded.discard)(data[1])

    def on_tree_select(self, _):
        if self.filling:
            return
        groups = self.selected_groups()
        self.shown_key = groups[0].key if groups else None
        self.update_buttons()
        self.show_inspector()

    def on_tree_key(self, evt):
        if evt.GetKeyCode() == wx.WXK_DELETE:
            self.remove_selected()
        else:
            evt.Skip()

    def on_tree_menu(self, evt):
        menu = wx.Menu()
        item = menu.Append(wx.ID_ANY, "Remove\tDel")
        item.Enable(self.remove_btn.IsEnabled())
        menu.Bind(wx.EVT_MENU, lambda e: self.remove_selected(), item)
        groups = self.selected_groups()
        if any(self.changes.marked(self.lib_name, g.key) for g in groups):
            item = menu.Append(wx.ID_ANY, "Keep (cancel the removal)")
            menu.Bind(wx.EVT_MENU, lambda e: self.keep(groups), item)
        staged = [g for g in groups if g.staged]
        if staged:
            item = menu.Append(wx.ID_ANY, "Cancel this import" if len(staged) == 1
                               else "Cancel these imports")
            menu.Bind(wx.EVT_MENU, lambda e: self.window.unstage([g.staged for g in staged]),
                      item)
        self.tree.PopupMenu(menu)
        menu.Destroy()

    # ================================================================ actions
    def remove_selected(self) -> None:
        for g in self.selected_groups():
            if g.origin != review.STAGED and not self.changes.marked(self.lib_name, g.key):
                self.changes.mark(self.lib_name, g.key, g.component)
        self.window.refresh()

    def keep(self, groups: List[Group]) -> None:
        for g in groups:
            self.changes.unmark(self.lib_name, g.key)
        self.window.refresh()

    def on_resolve_menu(self, evt):
        menu = wx.Menu()
        for value, label in CHOICES:
            item = menu.Append(wx.ID_ANY, label + " (every conflict)")
            menu.Bind(wx.EVT_MENU, lambda e, v=value: self.resolve_all(v), item)
        btn = evt.GetEventObject()
        btn.PopupMenu(menu, (0, btn.GetSize().height))
        menu.Destroy()

    def resolve_all(self, value: str) -> None:
        for g in self.groups:
            for p in g.conflicts:
                if p.item is not None:         # a 3D model follows its footprint
                    p.item.resolution = value
        self.window.refresh()

    def on_discard(self) -> None:
        name = self.lib_name
        if ask(self, f"Discard the {self.changes.count(name)} pending change(s) of {name}?\n\n"
                     f"Staged imports are cancelled and removal marks are cleared. "
                     f"Nothing was written to the library.", "Discard changes",
               yes="Discard", no="Keep them"):
            self.window.discard_changes(name)

    # ================================================================ inspector
    def show_inspector(self) -> None:
        panel = self.inspector
        panel.Freeze()
        try:
            panel.DestroyChildren()
            sizer = panel.GetSizer()
            sizer.Clear()
            g = self.by_key.get(self.shown_key) if self.shown_key else None
            if g is None:
                hint = wx.StaticText(panel, label="Select a component to see it here, choose "
                                                  "what to do with a conflict, or remove it.")
                hint.SetForegroundColour(Dark.MUTED)
                hint.Wrap(self.FromDIP(260))
                sizer.Add(hint, 0, wx.ALL, 10)
            else:
                self._inspect(panel, sizer, g)
            dress(panel)
            panel.Layout()
            panel.FitInside()
        finally:
            panel.Thaw()

    def _inspect(self, panel, sizer, g: Group) -> None:
        title = wx.StaticText(panel, label=g.title)
        title.SetFont(title.GetFont().Bold().Larger())
        title.SetForegroundColour(Dark.FG)
        sizer.Add(title, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        restored = g.staged is not None and g.staged.plan.from_version
        origin = wx.StaticText(panel, label=("Restored, not written yet" if restored
                                             else ORIGIN_LABEL[g.origin])
                               + (f"  ·  {g.subtitle}" if g.subtitle else ""))
        origin.SetForegroundColour(Dark.MUTED)
        origin.Wrap(self.FromDIP(330))
        sizer.Add(origin, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        if g.pin_errors:                       # first: nothing matters more
            self._note(panel, sizer, pinout.TITLE, Dark.ALERT, bold=True)
            for text in g.pin_errors:
                self._note(panel, sizer, text, Dark.ALERT)

        previews = wx.BoxSizer(wx.HORIZONTAL)
        for kind in ("symbol", "footprint"):
            part = next((p for p in g.parts if p.kind == kind and p.change != review.MISSING),
                        None)
            if part is None:
                continue
            # Like in KiCad: symbols on paper, footprints on a dark board.
            view = SvgView(panel, KIND_LABEL[kind], card=wx.Colour(236, 236, 232)
                           if kind == "symbol" else wx.Colour(0, 0, 0))
            previews.Add(view, 0, wx.RIGHT, 8)
            self.window.request_preview(g, part, view)
        if previews.GetItemCount():
            sizer.Add(previews, 0, wx.ALL, 10)

        if g.origin == review.STAGED:
            self._inspect_staged(panel, sizer, g)
        else:
            self._inspect_existing(panel, sizer, g)

    def _note(self, panel, sizer, text: str, colour: wx.Colour, bold: bool = False) -> None:
        t = wx.StaticText(panel, label=text.replace("&", "&&"))
        if bold:
            t.SetFont(t.GetFont().Bold())
        t.SetForegroundColour(colour)
        t.Wrap(self.FromDIP(330))
        sizer.Add(t, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

    def _inspect_staged(self, panel, sizer, g: Group) -> None:
        grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=10)
        grid.AddGrowableCol(0)
        for p in g.parts:
            label = wx.StaticText(panel, label=f"{KIND_LABEL[p.kind]}  {p.name}")
            label.SetForegroundColour(Dark.CHANGES.get(p.change, Dark.FG))
            grid.Add(label, 0, wx.ALIGN_CENTER_VERTICAL)
            item = p.item
            if item is not None and item.conflict == "different":
                choice = DropDown(panel, choices=["Choose…"] + [c[1] for c in CHOICES])
                values = [None] + [c[0] for c in CHOICES]
                choice.SetSelection(values.index(item.resolution))
                choice.Bind(wx.EVT_CHOICE,
                            lambda e, it=item, vals=values: self._resolve(it, vals[e.GetInt()]))
                if item.resolution is None:
                    choice.SetToolTip("This item differs from the one already in the library")
                grid.Add(choice, 0, wx.EXPAND)
            else:
                state = wx.StaticText(panel, label=(CHANGE_LABEL.get(p.change, "") + (
                    f" ({p.note})" if p.note and p.change not in (review.IDENTICAL,) else "")))
                state.SetForegroundColour(Dark.MUTED)
                grid.Add(state, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(grid, 0, wx.EXPAND | wx.ALL, 10)
        if g.conflicts:
            warn = wx.StaticText(panel, label="⚠ Choose what to do for each item in conflict: "
                                              "the changes cannot be applied before.")
            warn.SetForegroundColour(Dark.CHANGES[review.CONFLICT])
            warn.Wrap(self.FromDIP(330))
            sizer.Add(warn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        for w in g.unlinked + g.staged.plan.warnings:
            self._note(panel, sizer, "! " + w, Dark.WARN)
        cancel = wx.Button(panel, label="Cancel this restoration" if g.staged.plan.from_version
                           else "Cancel this import")
        cancel.Bind(wx.EVT_BUTTON, lambda e: self.window.unstage([g.staged]))
        sizer.Add(cancel, 0, wx.ALL, 10)

    def _resolve(self, item, value) -> None:
        item.resolution = value
        wx.CallAfter(self.window.refresh)  # the drop-down is rebuilt

    def _inspect_existing(self, panel, sizer, g: Group) -> None:
        marked = self.changes.marked(self.lib_name, g.key)
        if marked:
            head = wx.StaticText(panel, label="Will be removed. Untick what must stay:")
            head.SetForegroundColour(Dark.CHANGES[review.REMOVE])
            sizer.Add(head, 0, wx.LEFT | wx.RIGHT, 10)
        for p in g.parts:
            if marked and p.change != review.MISSING:
                box = wx.CheckBox(panel, label=f"{KIND_LABEL[p.kind]}  {p.name}")
                box.SetValue(p.name in getattr(marked, p.kind + "s"))
                box.Bind(wx.EVT_CHECKBOX, lambda e, part=p: self._tick(g, part, e.IsChecked()))
                box.SetForegroundColour(Dark.FG)
                sizer.Add(box, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
                if p.note:
                    note = wx.StaticText(panel, label="      " + p.note)
                    note.SetForegroundColour(Dark.MUTED)
                    sizer.Add(note, 0, wx.LEFT | wx.RIGHT, 10)
            else:
                text = f"{KIND_LABEL[p.kind]}  {p.name}"
                if p.change != review.UNCHANGED:
                    text += f"    {CHANGE_LABEL[p.change]}"
                t = wx.StaticText(panel, label=text)
                t.SetForegroundColour(Dark.CHANGES.get(p.change, Dark.FG))
                sizer.Add(t, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        missing = [p for p in g.parts if p.change == review.MISSING]
        look = self.session.looks.get(self.lib_name)
        if missing and look:
            known = all((p.kind, p.name) in look.known for p in missing)
            t = wx.StaticText(panel, label=(
                "\"History…\" can bring it back." if known else "No version of the history has it: "
                "import its archive again to bring it back."))
            t.SetForegroundColour(Dark.MUTED)
            t.Wrap(self.FromDIP(330))
            sizer.Add(t, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        if not g.component:                        # nothing left to remove
            return
        if marked:
            btn = wx.Button(panel, label="Keep this component")
            btn.Bind(wx.EVT_BUTTON, lambda e: self.keep([g]))
        else:
            btn = wx.Button(panel, label="Remove this component")
            btn.Bind(wx.EVT_BUTTON, lambda e: self._mark(g))
        sizer.Add(btn, 0, wx.ALL, 10)

    def _mark(self, g: Group) -> None:
        self.changes.mark(self.lib_name, g.key, g.component)
        wx.CallAfter(self.window.refresh)

    def _tick(self, g: Group, part: Part, on: bool) -> None:
        marked = self.changes.marked(self.lib_name, g.key)
        if marked is None:
            return
        names = getattr(marked, part.kind + "s")
        if on and part.name not in names:
            names.append(part.name)
        elif not on and part.name in names:
            names.remove(part.name)
        self.changes.mark(self.lib_name, g.key, marked)   # nothing ticked: no removal
        wx.CallAfter(self.window.refresh)
