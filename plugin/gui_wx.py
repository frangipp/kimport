"""kimport main window (wxPython): one window, four steps.

The band at the top shows the steps in the order they are used, and every step
can be opened at any time:

1. Libraries: the project and the libraries (``config_panel``);
2. Import: archives and component folders (``import_page``);
3. Standardize: place kept for a later version;
4. Review: what will change in the active library, then "Apply" (``review_page``).

Launched by KiCad through the IPC API: the plugin's venv is created with
``--system-site-packages``, so the wxPython shipped with KiCad is used.

The logic (import, removal, history, review) lives in the ``kimport`` package;
this module only displays it. Long operations go through ``worker.Worker``
(background).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional

import wx

from config_panel import LibrariesPage
from import_page import ImportPage
from kimport import __version__, catalog, review
from kimport.catalog import ERROR_MARK, ArchiveRow
from kimport.config import Config
from kimport.importer import Importer
from kimport.kicad_env import find_kicad_cli, kicad_pid, process_alive
from kimport.kicadcli import KicadCli
from kimport.library import Library
from kimport.preview import Previewer
from review_page import ReviewPage
from ui_common import (RELOAD_NOTE, Dark, DropDown, LogView, StepBar, app_icons, apply_theme,
                       ask, ask_save, enable_dark_mode, fit_on_screen, prepare_process)
from worker import Worker

# Longest wait for the current task when closing (seconds).
SHUTDOWN_TIMEOUT = 60
STEPS = ("Libraries", "Import", "Standardize", "Review")
LIBRARIES, IMPORT, STANDARDIZE, REVIEW = range(4)
PREPARING = "Preparing…"


class StandardizePage(wx.Panel):
    """Third step: the place is ready, the feature comes later."""

    def __init__(self, parent, frame: "MainFrame"):
        super().__init__(parent)
        v = wx.BoxSizer(wx.VERTICAL)
        v.AddStretchSpacer()
        title = wx.StaticText(self, label="Standardize components")
        title.SetFont(title.GetFont().Bold().Larger().Larger())
        v.Add(title, 0, wx.ALIGN_CENTER | wx.BOTTOM, 10)
        text = wx.StaticText(self, label=(
            "Coming soon: make the imported components follow your conventions (names, "
            "fields, reference prefixes, 3D model placement) before they are written to "
            "the library."), style=wx.ALIGN_CENTER_HORIZONTAL)
        text.Wrap(self.FromDIP(520))
        text.SetForegroundColour(Dark.MUTED)
        v.Add(text, 0, wx.ALIGN_CENTER)
        v.AddStretchSpacer()
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        nxt = wx.Button(self, label="Next: Review  →")
        nxt.Bind(wx.EVT_BUTTON, lambda e: frame.go(REVIEW))
        row.Add(nxt, 0)
        v.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.log = LogView(self)
        self.log.SetMinSize(self.FromDIP(wx.Size(-1, 90)))
        v.Add(self.log, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(v)


class MainFrame(wx.Frame):
    def __init__(self, native_dark: bool = False):
        super().__init__(None, title=f"kimport {__version__} - Import components into KiCad")
        self.SetIcons(app_icons())
        self.native_dark = native_dark
        self.cfg = Config.load()
        self.entries: List[catalog.Entry] = []     # history of every library
        self.rows: List[ArchiveRow] = []           # one per archive
        self.changes = review.ChangeSet()
        self._content: Dict[str, review.LibraryContent] = {}
        self.worker = Worker()                     # writes, analyses: one at a time, in order
        self.preview_worker = Worker()             # drawings: never wait behind an import
        self.previewer = Previewer(KicadCli(find_kicad_cli(self.cfg.kicad_cli)))
        self.watcher = None
        self.page = -1

        panel = wx.Panel(self)
        v = wx.BoxSizer(wx.VERTICAL)
        top = wx.BoxSizer(wx.HORIZONTAL)
        self.steps = StepBar(panel, STEPS, self.go)
        self.steps.muted[STANDARDIZE] = True
        top.Add(self.steps, 1, wx.EXPAND | wx.RIGHT, 12)
        top.Add(wx.StaticText(panel, label="Active library:"), 0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.lib_choice = DropDown(panel)
        self.lib_choice.SetToolTip("The library that receives the imports, and the one "
                                   "shown in the Review step")
        self.lib_choice.Bind(wx.EVT_CHOICE, self.on_switch_library)
        top.Add(self.lib_choice, 0, wx.ALIGN_CENTER_VERTICAL)
        v.Add(top, 0, wx.EXPAND | wx.ALL, 8)
        self.notice = wx.StaticText(panel, label="")
        self.notice.SetForegroundColour(Dark.WARN)
        v.Add(self.notice, 0, wx.LEFT | wx.RIGHT, 10)

        self.book = wx.Simplebook(panel)
        self.libraries_page = LibrariesPage(self.book, self.cfg, self.on_settings_saved,
                                            lambda: self.go(IMPORT))
        self.import_page = ImportPage(self.book, self)
        self.standardize_page = StandardizePage(self.book, self)
        self.review_page = ReviewPage(self.book, self)
        for page in (self.libraries_page, self.import_page, self.standardize_page,
                     self.review_page):
            self.book.AddPage(page, "")
        v.Add(self.book, 1, wx.EXPAND)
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
        fit_on_screen(self, 1060, 760)
        self.go(IMPORT if self.cfg.configured else LIBRARIES)
        if self.cfg.problem:
            wx.CallAfter(wx.MessageBox, self.cfg.problem, "kimport settings",
                         wx.OK | wx.ICON_WARNING, self)

    # ================================================================ state
    @property
    def libraries(self) -> Dict[str, Library]:
        return self.cfg.all_libraries()

    def active_name(self) -> str:
        return self.cfg.profile().name if self.cfg.configured else ""

    def active_library(self) -> Optional[Library]:
        return self.cfg.library() if self.cfg.configured else None

    def importer(self, name: Optional[str] = None) -> Importer:
        return Importer(self.cfg.library(name), KicadCli(find_kicad_cli(self.cfg.kicad_cli)))

    def content(self, lib: Library) -> review.LibraryContent:
        """What the library holds (read once, until it changes)."""
        if lib.name not in self._content:
            self._content[lib.name] = review.LibraryContent.read(lib)
        return self._content[lib.name]

    def preparing(self) -> int:
        return sum(1 for r in self.rows if r.task == PREPARING)

    def reload(self) -> None:
        """Read the settings and the histories again; archives being worked on stay."""
        try:
            self.entries = catalog.history_entries(self.libraries)
        except (OSError, ValueError) as e:
            self.entries = []
            self.import_page.log.SetValue(f"{ERROR_MARK}Unreadable history: {e}")
        old = {r.key: r for r in self.rows}
        rows = catalog.archive_rows(self.entries)
        for r in rows:                         # keep what is known of the archives
            prev = old.pop(r.key, None)
            if prev is not None:
                r.plan, r.staged, r.task, r.error, r.analysis = (
                    prev.plan, prev.staged, prev.task, prev.error, prev.analysis)
                r.archive_path = prev.archive_path or r.archive_path
        for prev in old.values():              # added in this session, not imported yet
            if (prev.plan is not None or prev.busy or prev.error or prev.staged
                    or (prev.archive_path and not prev.entries)):
                prev.entries = []
                rows.append(prev)
        self.rows = rows
        self._content.clear()
        self.lib_choice.SetItems(self.cfg.names())
        if self.cfg.configured:
            self.lib_choice.SetStringSelection(self.cfg.profile().name)
        self.lib_choice.Enable(self.cfg.configured)
        cli = find_kicad_cli(self.cfg.kicad_cli)
        self.notice.SetLabel("" if cli else "⚠ kicad-cli not found: legacy formats cannot be "
                                            "converted and there is no preview")
        self.notice.Show(not cli)
        self.refresh()

    def refresh(self) -> None:
        self.import_page.show(self.rows)
        self.review_page.refresh()
        self._update_steps()

    def changes_updated(self) -> None:
        self.review_page.refresh()
        self._update_steps()

    def _update_steps(self) -> None:
        name = self.active_name()
        count = self.changes.count(name) if name else 0
        conflicts = review.unresolved(self.review_page.groups)
        self.steps.set_badge(REVIEW, f"⚠ {conflicts}" if conflicts else str(count) if count
                             else "")
        new = sum(1 for r in self.rows if r.status == catalog.PENDING and r.plan is not None)
        self.steps.set_badge(IMPORT, str(new) if new else "")
        self.steps.set_badge(LIBRARIES, "!" if not self.cfg.configured else "")
        self.import_page.update_buttons()

    # ================================================================ steps
    def go(self, index: int) -> None:
        if index == self.page:
            return
        if self.page == LIBRARIES and self.libraries_page.dirty and self.cfg.configured:
            answer = ask_save(self, "The library settings have unsaved changes.",
                              "Library settings")
            if answer == wx.ID_CANCEL:
                return
            if answer == wx.ID_YES and not self.save_settings():
                return
            if answer == wx.ID_NO:
                self.libraries_page.load(self.cfg)
        if index != LIBRARIES and not self.cfg.configured:
            wx.MessageBox("Configure a library first, then click Save.", "kimport",
                          wx.OK | wx.ICON_INFORMATION, self)
            index = LIBRARIES
        self.page = index
        self.book.ChangeSelection(index)
        self.steps.select(index)
        if index == REVIEW:
            self.review_page.refresh()

    def save_settings(self) -> bool:
        if self.worker.busy:
            wx.MessageBox("Wait for the current tasks to finish before changing the settings.",
                          "kimport", wx.OK | wx.ICON_INFORMATION, self)
            return False
        return self.libraries_page.save(self.active_name() or None)

    def on_settings_saved(self, msg: str, tables_changed: bool) -> None:
        self.cfg = Config.load()
        names = set(self.cfg.names())
        for name in list(self.changes.libraries()):   # library deleted or renamed
            if name not in names:
                self.changes.clear(name)
                for r in self.rows:
                    if name in r.staged:
                        r.staged.remove(name)
        self.previewer.cli = KicadCli(find_kicad_cli(self.cfg.kicad_cli))
        self.previewer.forget()
        self.libraries_page.load(self.cfg)
        self.reload()
        if tables_changed:
            wx.MessageBox(msg + "\n\n" + RELOAD_NOTE, "KiCad libraries",
                          wx.OK | wx.ICON_INFORMATION, self)

    def on_switch_library(self, _):
        self.cfg.active = self.lib_choice.GetStringSelection()
        self.cfg.save()
        self.review_page.shown_key = None
        self.refresh()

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

    # ================================================================ step 2: archives
    def add_archives(self, paths: List[Path]) -> None:
        if not self.cfg.configured:
            wx.MessageBox("Configure a library first.", "kimport", parent=self)
            return
        imp = self.importer()
        added = []
        for p in paths:
            row = next((r for r in self.rows if r.archive_path and Path(r.archive_path) == p),
                       None)
            if row is None:
                row = next((r for r in self.rows if r.key[0] == p.name.lower()), None)
            if row is not None and row.busy:
                continue
            if row is None:
                row = ArchiveRow(archive=p.name, archive_path=str(p))
                self.rows.append(row)
            row.archive_path, row.task, row.error = str(p), catalog.ANALYZING, ""
            added.append(row)
            self.worker.submit(lambda p=p: imp.analyze(p),
                               lambda ok, res, r=row: self._analyzed(r, ok, res))
        if added:
            self.import_page.add_paths_hint(paths)
            self.import_page.show(self.rows, select=added)
            self._update_steps()

    def _analyzed(self, row: ArchiveRow, ok: bool, res) -> None:
        row.task = ""
        if not any(r is row for r in self.rows):  # forgotten in the meantime
            if ok:
                res.cleanup()
            return
        if ok:
            row.set_plan(res)
            # Same archive as a row of the history (found once the reference is known).
            twin = next((r for r in self.rows if r is not row and r.key == row.key), None)
            if twin is not None:
                twin.set_plan(row.plan)
                row.plan = None
                twin.archive_path = row.archive_path
                self.rows = [r for r in self.rows if r is not row]
                row = twin
        else:
            row.error = f"{ERROR_MARK}{row.archive}: {res}"
        self.import_page.show(self.rows)
        sel = self.import_page.selected()
        if len(sel) == 1 and sel[0] is row:
            self.import_page.log.SetValue(row.detail)
        self._update_steps()

    def stage(self, rows: List[ArchiveRow]) -> None:
        """Prepare the import of ``rows`` into the active library, then open the
        review. Nothing is written."""
        name = self.active_name()
        imp, libs = self.importer(), self.libraries
        report = []
        for row in rows:
            if row.busy or row.error or not row.available:
                continue
            if name in row.staged:
                report.append(f"{row.reference or row.archive} is already waiting in the review.")
                continue
            plan, row.plan = row.plan, None   # the staged import takes the analysis over
            row.task = PREPARING

            def job(plan=plan, row=row):
                if plan is not None:
                    imp.check_conflicts(plan)  # the active library may have changed
                    return plan
                return catalog.plan_for(row, imp, libs)

            self.worker.submit(job, lambda ok, res, r=row, n=name: self._staged(r, n, ok, res))
        if report:
            self.review_page.log.SetValue("\n".join(report))
        self.import_page.show(self.rows)
        self.go(REVIEW)
        self.review_page.refresh()
        self._update_steps()

    def _staged(self, row: ArchiveRow, library: str, ok: bool, res) -> None:
        row.task = ""
        if not ok:
            row.error = f"{ERROR_MARK}{row.reference or row.archive}: {res}"
            self.review_page.log.SetValue(row.error)
        elif library not in self.cfg.names():
            res.cleanup()
        else:
            self.changes.stage(review.StagedImport(library, res, row.archive))
            row.staged.append(library)
            row.reference = row.reference or res.reference
        self.import_page.show(self.rows)
        self.changes_updated()

    def unstage(self, staged: List[review.StagedImport]) -> None:
        for s in staged:
            if s is None:
                continue
            self.previewer.forget(s.plan)
            self.changes.unstage(s)
            for r in self.rows:
                if r.archive == s.archive and s.library in r.staged and (
                        not r.reference or r.reference == s.reference):
                    r.staged.remove(s.library)
                    break
        self.review_page.shown_key = None
        self.import_page.show(self.rows)
        self.changes_updated()

    def forget_rows(self, rows: List[ArchiveRow]) -> None:
        tracked = [r for r in rows if r.entries]
        if tracked and not ask(
                self, f"Forget {len(rows)} archive(s)?\n\nThey disappear from this list and "
                      f"kimport no longer tracks them. Their files stay in the libraries "
                      f"(remove them in the Review step).", "Forget",
                yes="Forget", no="Cancel"):
            return
        libs = self.libraries
        for r in rows:
            for e in r.entries:
                catalog.forget(e, libs)
            r.discard_plan()
            for s in [s for s in self.changes.imports if s.archive == r.archive
                      and s.library in r.staged]:
                self.changes.unstage(s)
        self.rows = [r for r in self.rows if all(r is not x for x in rows)]
        self.import_page.log.SetValue("")
        self.reload()

    def set_watching(self, on: bool) -> None:
        from kimport.watcher import DownloadWatcher

        if on:
            dirs = [Path(d) for d in self.cfg.watch_dirs]
            self.watcher = DownloadWatcher(dirs, self.cfg.watch_pattern)
            self.timer.Start(1500)
            self.import_page.log.SetValue("Watching: " + ", ".join(map(str, dirs)))
        else:
            self.timer.Stop()
            self.watcher = None

    def on_timer(self, _):
        if self.watcher:
            new = self.watcher.poll()
            if new:
                self.add_archives(new)
                self.RequestUserAttention()

    # ================================================================ step 4: review
    def request_preview(self, group: review.Group, part: review.Part, view) -> None:
        if not self.previewer.available:
            view.set_svg(None, "kicad-cli needed")
            return
        view.set_svg(None, "…")
        lib = self.active_library()
        plan = group.staged.plan if group.staged else None

        def job():
            if plan is not None:
                return self.previewer.staged_item(plan, part.kind, part.name)
            return self.previewer.library_item(lib, part.kind, part.name)

        def done(ok, res):
            try:
                view.set_svg(res if ok else None, "" if ok else "no preview")
            except RuntimeError:  # the panel was rebuilt in the meantime
                pass

        self.preview_worker.submit(job, done)

    def discard_changes(self, name: str) -> None:
        for s in self.changes.imports_for(name):
            self.previewer.forget(s.plan)
        self.changes.clear(name)
        for r in self.rows:
            if name in r.staged:
                r.staged.remove(name)
        self.review_page.shown_key = None
        self.review_page.log.SetValue(f"Pending changes of {name} discarded.")
        self.import_page.show(self.rows)
        self.changes_updated()

    def apply_changes(self) -> None:
        name = self.active_name()
        if not name or not self.changes.count(name) or self.worker.busy:
            return
        lib, imp = self.cfg.library(name), self.importer(name)
        staged = list(self.changes.imports_for(name))
        removals = dict(self.changes.removals.get(name, {}))
        self.ensure_registered(lib)
        self.review_page.log.SetValue(f"Writing the changes to {name}…")
        self.worker.submit(lambda: review.apply_changes(lib, imp, staged, removals),
                           lambda ok, res: self._applied(name, staged, ok, res))
        self.review_page.update_buttons()

    def _applied(self, name: str, staged: List[review.StagedImport], ok: bool, res) -> None:
        if not ok:
            self.review_page.log.SetValue(f"{ERROR_MARK}Nothing applied: {res}")
            self.review_page.update_buttons()
            return
        self.changes.removals.pop(name, None)
        for s in res.applied:
            self.previewer.forget(s.plan)
            self.changes.unstage(s)
            for r in self.rows:
                if r.archive == s.archive and name in r.staged:
                    r.staged.remove(name)
                    r.analysis = ""
                    break
        tail = "" if res.errors else (
            "\n\nIn KiCad, reload the libraries (or reopen the editor) to see the changes.")
        self.review_page.log.SetValue(res.text() + tail)
        self.review_page.shown_key = None
        self.reload()

    # ================================================================ closing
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
        waiting = self.changes.count()
        if evt.CanVeto() and (pending or waiting):
            lines = []
            if waiting:
                lines.append(f"{waiting} change(s) not applied will be lost.")
            if pending:
                lines.append(f"{pending} task(s) still running or queued. The task in "
                             f"progress is finished first so no library is left half-written; "
                             f"queued tasks are cancelled.")
            if not ask(self, "\n\n".join(lines) + "\n\nQuit anyway?", "Quit kimport",
                       yes="Quit", no="Keep working"):
                evt.Veto()
                return
        self.timer.Stop()
        self.kicad_timer.Stop()
        self.Hide()
        with wx.BusyCursor():
            self.preview_worker.shutdown(timeout=5)
            self.worker.shutdown(timeout=SHUTDOWN_TIMEOUT)
        for r in self.rows:
            r.discard_plan()
        self.changes.discard_all()
        self.previewer.close()
        evt.Skip()


def run():
    prepare_process()  # before wx.App: sharp text and taskbar icon
    app = wx.App()
    native_dark = enable_dark_mode(app)
    MainFrame(native_dark).Show()
    app.MainLoop()
