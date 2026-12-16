"""kimport main window (wxPython).

Launched by KiCad through the IPC API: the plugin's venv is created with
``--system-site-packages``, so the wxPython shipped with KiCad is used.

The logic (import, copy, removal, history) lives in the ``kimport`` package; this
module only displays it. Long operations go through ``worker.Worker``
(background). See also ``config_dialog`` and ``ui_common``.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Dict, List, Optional

import wx

from config_dialog import ConfigDialog
from kimport import __version__, catalog
from kimport.catalog import ERROR_MARK, Entry
from kimport.config import Config
from kimport.importer import POLICIES, Importer
from kimport.kicad_env import find_kicad_cli, kicad_pid, process_alive
from kimport.kicadcli import KicadCli
from kimport.library import Library
from ui_common import (RELOAD_NOTE, CopyableLines, CopyableText, Dark, DropDown, LogView,
                       app_icons, apply_theme, ask, enable_dark_mode, fit_on_screen, prepare_process,
                       show_error)
from worker import Worker

# Longest wait for the current task when closing (seconds).
SHUTDOWN_TIMEOUT = 60

POLICY_LABELS = {
    "replace": "Replace (with backup)",
    "rename": "Keep both (rename)",
    "skip": "Keep the existing one",
}


class FileDrop(wx.FileDropTarget):
    def __init__(self, frame: "MainFrame"):
        super().__init__()
        self.frame = frame

    def OnDropFiles(self, x, y, filenames):
        self.frame.add_archives([Path(f) for f in filenames])
        return True


class MainFrame(wx.Frame):
    COLS = (("Archive", 220), ("Source", 240), ("Reference", 150), ("Library", 110),
            ("Status", 90), ("Date", 130))

    def __init__(self, native_dark: bool = False):
        super().__init__(None, title=f"kimport {__version__} - Import components into KiCad")
        self.SetIcons(app_icons())
        self.native_dark = native_dark
        self.cfg = Config.load()
        self.entries: List[Entry] = []
        self.report: List[str] = []   # report of the running tasks
        self.worker = Worker()
        self.watcher = None

        panel = wx.Panel(self)
        v = wx.BoxSizer(wx.VERTICAL)

        top = wx.BoxSizer(wx.HORIZONTAL)
        top.Add(wx.StaticText(panel, label="Active library:"), 0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.lib_choice = DropDown(panel)
        self.lib_choice.Bind(wx.EVT_CHOICE, self.on_switch_library)
        top.Add(self.lib_choice, 0, wx.RIGHT, 6)
        b = wx.Button(panel, label="Settings…")
        b.Bind(wx.EVT_BUTTON, self.on_setup)
        top.Add(b)
        v.Add(top, 0, wx.EXPAND | wx.ALL, 8)
        self.info = CopyableLines(panel, 3, fit=True)
        v.Add(self.info, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        self.list = wx.ListCtrl(panel, style=wx.LC_REPORT)
        for i, (c, w) in enumerate(self.COLS):
            self.list.InsertColumn(i, c, width=self.FromDIP(w))
        self.list.SetMinSize(self.FromDIP(wx.Size(300, 120)))
        self.list.SetDropTarget(FileDrop(self))
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_select)
        self.list.Bind(wx.EVT_CONTEXT_MENU, self.on_context_menu)
        self.list.Bind(wx.EVT_KEY_DOWN, self.on_list_key)
        v.Add(self.list, 2, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        v.Add(CopyableText(panel, "Drag and drop .zip archives onto the list. Right-click a row "
                                  "for more actions (copy, forget…)."), 0,
              wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        self.detail = LogView(panel)
        self.detail.SetMinSize(self.FromDIP(wx.Size(-1, 90)))
        v.Add(self.detail, 1, wx.EXPAND | wx.ALL, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, handler in (("Open archives…", self.on_add),
                               ("Add to a library ▾", self.on_add_to_menu),
                               ("Remove from library", self.on_remove),
                               ("Forget", self.on_forget)):
            btn = wx.Button(panel, label=label)
            btn.Bind(wx.EVT_BUTTON, handler)
            row.Add(btn, 0, wx.RIGHT, 6)
            if label == "Forget":
                btn.SetToolTip("Remove from this list: kimport no longer tracks the component "
                               "(its files stay in the library)")
        v.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.watch = wx.CheckBox(panel, label="Watch the Downloads folder")
        self.watch.Bind(wx.EVT_CHECKBOX, self.on_watch)
        row.Add(self.watch, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
        row.AddStretchSpacer()
        row.Add(wx.StaticText(panel, label="If the component exists:"), 0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.policy = DropDown(panel, choices=[POLICY_LABELS[p] for p in POLICIES])
        self.policy.SetSelection(POLICIES.index(self.cfg.policy)
                                 if self.cfg.policy in POLICIES else 0)
        row.Add(self.policy, 0, wx.RIGHT, 12)
        imp = wx.Button(panel, label="Import")
        imp.Bind(wx.EVT_BUTTON, self.on_import)
        row.Add(imp)
        v.Add(row, 0, wx.EXPAND | wx.ALL, 8)

        panel.SetSizer(v)
        frame_sizer = wx.BoxSizer(wx.VERTICAL)  # the panel always follows the window
        frame_sizer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(frame_sizer)
        apply_theme(self, native_dark)

        self.timer = wx.Timer(self)            # watches the downloads
        self.Bind(wx.EVT_TIMER, self.on_timer, self.timer)
        self.kicad = kicad_pid()               # closes together with KiCad
        self.kicad_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self.on_kicad_timer, self.kicad_timer)
        if self.kicad:
            self.kicad_timer.Start(2000)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.reload()
        fit_on_screen(self, 1000, 680)
        if not self.cfg.configured:
            wx.CallAfter(self.on_setup, None)

    # ----------------------------------------------------------- state
    @property
    def libraries(self) -> Dict[str, Library]:
        return self.cfg.all_libraries()

    def importer(self, name: Optional[str] = None) -> Importer:
        return Importer(self.cfg.library(name), KicadCli(find_kicad_cli(self.cfg.kicad_cli)))

    def reload(self) -> None:
        """Read the settings and history again; pending archives stay."""
        pending = [e for e in self.entries
                   if e.plan is not None or e.busy or e.status == catalog.ERROR]
        try:
            history = catalog.history_entries(self.libraries)
        except (OSError, ValueError) as e:
            history = []
            self.detail.SetValue(f"{ERROR_MARK}Unreadable history: {e}")
        self.entries = history + pending
        self.lib_choice.SetItems(self.cfg.names())
        if self.cfg.configured:
            self.lib_choice.SetStringSelection(self.cfg.profile().name)
            self._recheck_pending()
        self.refresh_header()
        self.refresh_list()

    def refresh_header(self) -> None:
        if not self.cfg.configured:
            self.info.set("No library configured.")
        else:
            lib = self.cfg.library()
            lines = [f"Project: {self.cfg.project_dir or 'none (absolute 3D paths)'}",
                     f"Library folder: {lib.display(lib.root)}"]
            if not find_kicad_cli(self.cfg.kicad_cli):
                lines.append("⚠ kicad-cli not found: legacy formats cannot be converted")
            self.info.set("\n".join(lines))
        self.info.lines[-1].SetForegroundColour(Dark.WARN)
        self.Layout()

    def refresh_list(self, select: Optional[List[int]] = None) -> None:
        """Redraw the list; keeps the selection unless ``select`` is given."""
        if select is None:
            keep = {id(e) for e in self.selected()}
            select = [i for i, e in enumerate(self.entries) if id(e) in keep]
            scroll = False
        else:
            scroll = True
        self.list.Freeze()
        try:
            self.list.DeleteAllItems()
            for i, e in enumerate(self.entries):
                for col, text in enumerate(e.row()):
                    if col == 0:
                        self.list.InsertItem(i, text)
                    else:
                        self.list.SetItem(i, col, text)
                colour = Dark.ROWS.get(e.status)
                if colour is not None:  # row background by state
                    self.list.SetItemBackgroundColour(i, colour)
                    self.list.SetItemTextColour(i, Dark.FG)
            for i in select:
                if 0 <= i < len(self.entries):
                    self.list.Select(i)
        finally:
            self.list.Thaw()
        if select and scroll:
            self.list.EnsureVisible(select[-1])

    def selected(self) -> List[Entry]:
        out, i = [], self.list.GetFirstSelected()
        while i != -1:
            if i < len(self.entries):
                out.append(self.entries[i])
            i = self.list.GetNextSelected(i)
        return out

    def _recheck_pending(self) -> None:
        """Pending archives target the active library."""
        if not self.cfg.configured:
            return
        imp = Importer(self.cfg.library())
        for e in self.entries:
            if e.plan is not None and not e.busy:
                imp.check_conflicts(e.plan)
                e.set_plan(e.plan, imp.lib.name)

    def _dedupe(self) -> None:
        """A component appears only once per library (the latest)."""
        seen, out = set(), []
        for e in reversed(self.entries):
            key = (e.library, tuple(sorted(e.component.symbols)),
                   tuple(sorted(e.component.footprints)))
            if e.plan is None and not e.busy and e.component and key in seen:
                continue
            seen.add(key)
            out.append(e)
        self.entries = list(reversed(out))

    def ensure_registered(self, lib: Library) -> None:
        """A library that receives a component must be in KiCad the way its profile
        asks: register it there if that is not done yet."""
        if not lib.profile.kicad or lib.is_registered():
            return
        try:
            res = lib.register()
        except (OSError, ValueError) as e:
            wx.MessageBox(f"Cannot add {lib.name} to KiCad: {e}", "kimport",
                          wx.OK | wx.ICON_WARNING, self)
            return
        wx.MessageBox(f"The library \"{lib.name}\" was added to KiCad "
                      f"({', '.join(f'{t} {s}' for t, s in res.items())}).\n\n" + RELOAD_NOTE,
                      "Library added", wx.OK | wx.ICON_INFORMATION, self)

    def _policy(self) -> str:
        return POLICIES[self.policy.GetSelection()]

    # ----------------------------------------------------------- background tasks
    def _start_batch(self) -> None:
        if not self.worker.busy:
            self.report = []

    def _job_done(self, text: str) -> None:
        """A task is done: update the list and the report."""
        self.report.append(text)
        self._dedupe()
        self.refresh_list()
        tail = ["Working… (the window stays usable)"] if self.worker.busy else \
            ["In KiCad, reload the libraries (or reopen the editor) to see the changes."]
        self.detail.SetValue("\n\n".join(self.report + tail))

    # ----------------------------------------------------------- archives
    def add_archives(self, paths: List[Path]) -> None:
        if not self.cfg.configured:
            wx.MessageBox("Configure a library first.", "kimport", parent=self)
            return
        imp = self.importer()
        known = {e.archive_path for e in self.entries if e.plan is not None or e.busy}
        first = len(self.entries)
        for p in paths:
            if str(p) in known:
                continue
            e = Entry(archive=p.name, archive_path=str(p), library=imp.lib.name,
                      status=catalog.ANALYZING)
            self.entries.append(e)
            self.worker.submit(lambda p=p: imp.analyze(p),
                               lambda ok, res, e=e: self._analyzed(e, ok, res))
        self.refresh_list(select=list(range(first, len(self.entries))))

    def _analyzed(self, e: Entry, ok: bool, res) -> None:
        if not any(x is e for x in self.entries):  # forgotten in the meantime
            if ok:
                res.cleanup()
            return
        if ok:  # conflicts with the current active library (it may have changed)
            Importer(self.cfg.library()).check_conflicts(res)
            e.set_plan(res, self.cfg.profile().name)
        else:
            e.status, e.detail = catalog.ERROR, f"{ERROR_MARK}{e.archive}: {res}"
        self.refresh_list()
        if self.list.GetSelectedItemCount() == 1 and self.selected()[0] is e:
            self.detail.SetValue(e.detail)

    def on_add(self, _):
        with wx.FileDialog(self, "Choose archives", wildcard="Zip archives (*.zip)|*.zip",
                           style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.add_archives([Path(p) for p in dlg.GetPaths()])

    def on_import(self, _):
        if not self.cfg.configured:
            return
        targets = [e for e in self.selected() if e.importable] or \
                  [e for e in self.entries if e.importable]
        if not targets:
            return
        imp = self.importer()
        self.ensure_registered(imp.lib)
        self._start_batch()
        policy = self._policy()
        for e in targets:
            e.status = catalog.IMPORTING
            self.worker.submit(lambda e=e: imp.apply(e.plan, policy),
                               lambda ok, res, e=e: self._imported(e, ok, res))
        self.refresh_list()
        self.detail.SetValue(f"Importing {len(targets)} component(s)… (the window stays usable)")

    def _imported(self, e: Entry, ok: bool, res) -> None:
        if ok:
            e.mark_imported(res)
            text = res.summary()
        else:
            e.status, e.detail = catalog.ERROR, f"{ERROR_MARK}{e.archive}: {res}"
            text = e.detail
        e.discard_plan()
        self._job_done(text)

    # ----------------------------------------------------------- add / remove
    def on_add_to_menu(self, evt):
        btn = evt.GetEventObject()
        menu = self._library_menu()
        btn.PopupMenu(menu, (0, btn.GetSize().height))
        menu.Destroy()

    def _library_menu(self) -> wx.Menu:
        menu = wx.Menu()
        for name in self.cfg.names():
            item = menu.Append(wx.ID_ANY, name)
            menu.Bind(wx.EVT_MENU, lambda e, n=name: self.add_to_library(n), item)
        return menu

    def add_to_library(self, target: str) -> None:
        entries = [e for e in self.selected() if e.status != catalog.ERROR and not e.busy]
        if not entries:
            wx.MessageBox("Select one or more components in the list.", "kimport", parent=self)
            return
        imp = self.importer(target)
        self.ensure_registered(imp.lib)
        self._start_batch()
        libs, policy = self.libraries, self._policy()
        for e in entries:
            if e.imported and e.library == target:
                self.report.append(f"{e.reference} is already in {target}.")
                continue
            new = not (e.plan is not None or (e.library == target and not e.imported))
            if new:  # copy: a new row for the target library
                dest = copy.copy(e)
                dest.library = target
                self.entries.append(dest)
            else:    # import (or re-import) of this row
                dest = e
            source, previous = copy.copy(e), e.status
            dest.status = catalog.IMPORTING
            self.worker.submit(
                lambda src=source: catalog.add_to_library(src, imp, libs, policy),
                lambda ok, res, d=dest, p=previous, n=new: self._added(d, ok, res, p, n))
        self.refresh_list()

    def _added(self, dest: Entry, ok: bool, res, previous: str, new: bool) -> None:
        if ok:
            dest.discard_plan()
            dest.mark_imported(res)
            self._job_done(res.summary())
        else:
            dest.status = previous
            if new:  # the copy failed: no row for the target library
                self.entries = [x for x in self.entries if x is not dest]
            self._job_done(f"{ERROR_MARK}{dest.reference or dest.archive}: {res}")

    def on_remove(self, _):
        entries = [e for e in self.selected() if e.imported]
        pending = [e for e in self.selected() if (e.plan is not None or e.status == catalog.ERROR)
                   and not e.busy]
        if pending:  # an archive not imported yet is simply dropped from the list
            self._drop(pending)
        if not entries:
            if not pending:
                wx.MessageBox("Select an imported component.", "kimport", parent=self)
            return
        lines = "\n".join(f"  {e.reference} ({e.library}): "
                          + ", ".join(e.component.symbols + e.component.footprints)
                          for e in entries)
        if not ask(self, f"Remove from their library:\n\n{lines}\n\nThe files are backed up "
                         f"in .kimport/backups.", "Remove from library", yes="Remove", no="Cancel"):
            return
        self._start_batch()
        libs = self.libraries
        for e in entries:
            lib = libs.get(e.library)
            if lib is None:
                continue
            self.worker.submit(lambda lib=lib, comp=e.component: lib.remove(comp),
                               lambda ok, res, e=e: self._removed(e, ok, res))

    def _removed(self, e: Entry, ok: bool, res) -> None:
        if not ok:
            self._job_done(f"{ERROR_MARK}{e.reference}: {res}")
            return
        e.status = catalog.REMOVED
        text = f"Removed from {e.library}:\n" + ("\n".join(f"  - {r}" for r in res) or "  (nothing)")
        e.detail += "\n\n" + text
        self._job_done(text)

    def on_forget(self, _):
        entries = [e for e in self.selected() if not e.busy]
        if not entries:
            wx.MessageBox("Select one or more rows.", "kimport", parent=self)
            return
        tracked = [e for e in entries if e.status in (catalog.IMPORTED, catalog.REMOVED)]
        if tracked and not ask(
                self, f"Forget {len(tracked)} component(s)?\n\nThey disappear from this list and "
                      f"kimport no longer tracks them. Their files stay in the library (use "
                      f"\"Remove from library\" first to delete them).", "Forget",
                yes="Forget", no="Cancel"):
            return
        libs = self.libraries
        for e in entries:
            catalog.forget(e, libs)
        self._drop(entries)

    def _drop(self, entries: List[Entry]) -> None:
        for e in entries:
            e.discard_plan()
        self.entries = [e for e in self.entries if all(e is not x for x in entries)]
        self.refresh_list(select=[])
        self.detail.SetValue("")

    # ----------------------------------------------------------- list
    def on_select(self, evt):
        if evt.GetIndex() < len(self.entries):
            self.detail.SetValue(self.entries[evt.GetIndex()].detail)

    def copy_selection(self) -> None:
        rows = ["\t".join(e.row()) for e in self.selected()]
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
        menu.AppendSubMenu(self._library_menu(), "Add to a library")
        menu.Bind(wx.EVT_MENU, self.on_remove, menu.Append(wx.ID_ANY, "Remove from library"))
        menu.Bind(wx.EVT_MENU, self.on_forget,
                  menu.Append(wx.ID_ANY, "Forget (remove from this list)\tDel"))
        self.list.PopupMenu(menu)
        menu.Destroy()

    # ----------------------------------------------------------- settings
    def on_switch_library(self, _):
        self.cfg.active = self.lib_choice.GetStringSelection()
        self.cfg.save()
        self._recheck_pending()
        self.refresh_header()
        self.refresh_list()

    def on_setup(self, _):
        if self.worker.busy:
            wx.MessageBox("Wait for the current imports to finish before changing the settings.",
                          "kimport", wx.OK | wx.ICON_INFORMATION, self)
            return
        dlg = ConfigDialog(self, self.cfg)
        apply_theme(dlg, self.native_dark)
        try:
            if dlg.ShowModal() == wx.ID_OK:
                try:
                    msg = dlg.apply()
                    self.detail.SetValue("Settings saved.\n\n" + msg)
                    if dlg.tables_changed:
                        wx.MessageBox(msg + "\n\n" + RELOAD_NOTE, "KiCad libraries",
                                      wx.OK | wx.ICON_INFORMATION, self)
                except Exception as e:  # noqa: BLE001 - shown to the user
                    show_error(self, "Settings", e)
        finally:
            dlg.Destroy()
        self.cfg = Config.load()
        self.reload()

    # ----------------------------------------------------------- watching
    def on_watch(self, _):
        from kimport.watcher import DownloadWatcher

        if self.watch.GetValue():
            dirs = [Path(d) for d in self.cfg.watch_dirs]
            self.watcher = DownloadWatcher(dirs, self.cfg.watch_pattern)
            self.timer.Start(1500)
            self.detail.SetValue("Watching: " + ", ".join(map(str, dirs)))
        else:
            self.timer.Stop()
            self.watcher = None

    def on_timer(self, _):
        if self.watcher:
            new = self.watcher.poll()
            if new:
                self.add_archives(new)
                self.RequestUserAttention()

    def on_kicad_timer(self, _):
        """KiCad closed: close too, without asking. The current task finishes
        (``on_close``), the pending ones are dropped."""
        if self.kicad and not process_alive(self.kicad):
            self.kicad_timer.Stop()
            for win in wx.GetTopLevelWindows():  # open modal dialogs included
                if isinstance(win, wx.Dialog) and win.IsModal():
                    win.EndModal(wx.ID_CANCEL)
            self.Close(force=True)
            # An open native message box would block the exit: force it, as on_close
            # has already stopped the worker thread.
            wx.CallLater(3000, os._exit, 0)

    def on_close(self, evt):
        pending = self.worker.pending
        if pending and evt.CanVeto() and not ask(
                self, f"{pending} task(s) still running or queued.\n\n"
                      "Quit anyway? The task in progress is finished first so no "
                      "library is left half-written; queued tasks are cancelled.",
                "Quit kimport", yes="Quit", no="Keep working"):
            evt.Veto()
            return
        self.timer.Stop()
        self.kicad_timer.Stop()
        self.Hide()
        with wx.BusyCursor():
            self.worker.shutdown(timeout=SHUTDOWN_TIMEOUT)
        for e in self.entries:
            e.discard_plan()
        evt.Skip()


def run():
    prepare_process()  # before wx.App: sharp text and taskbar icon
    app = wx.App()
    native_dark = enable_dark_mode(app)
    MainFrame(native_dark).Show()
    app.MainLoop()
