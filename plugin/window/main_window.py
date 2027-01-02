"""kimport main window (wxPython): one window, four steps.

The band at the top shows the steps in the order they are used, and every step
can be opened at any time:

1. Libraries: the project and the libraries (``libraries_page``);
2. Import: archives and component folders (``import_page``);
3. Standardize: the pending imports made to follow the standard (``standardize_page``);
4. Review: what will change in the active library, then "Apply" (``review_page``).

What is shown lives in ``kimport.app.session.Session``, which knows nothing of the window. The
window runs the jobs of the session in the background (``worker.Worker``), asks the
questions, and tells the pages to redraw. The pages never touch each other: they read the
session and call the window.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable, List, Optional, Set, Tuple

import wx

from kimport import __version__, checkout
from kimport.app.config import Config, same_folder
from kimport.app.preview import Previewer
from kimport.app.session import Session, first_settings
from kimport.importing import catalog, review
from kimport.importing.catalog import ERROR_MARK, ArchiveRow
from kimport.importing.watcher import DownloadWatcher
from kimport.kicad import api
from kimport.kicad import geometry as geo
from kimport.kicad.env import KicadProcess, kicad_pid
from kimport.libraries import registration
from kimport.libraries.library import Library
from kimport.libraries.versions import Key, Tree, Version
from kimport.search.easyeda import TERMS
from kimport.search.found import EASYEDA, KICAD, LIBRARY, Found
from kimport.search.sites import Site, open_page
from kimport.standard import engine as standardize
from kimport.standard import model, placement
from window.controls import model_view
from window.controls.activity import ActivityIndicator
from window.controls.dialogs import ask
from window.controls.drawings import StepBar
from window.controls.theme import (THEME, Dark, app_icons, apply_theme, enable_dark_mode,
                                   fit_on_screen, prepare_process, set_enabled)
from window.controls.widgets import Banner, DropDown
from window.pages.import_page import ImportPage
from window.pages.libraries_page import LibrariesPage
from window.pages.review_page import ReviewPage
from window.pages.standardize_page import StandardizePage
from window.worker import Collector, Worker

# Longest wait for the current task when closing (seconds).
SHUTDOWN_TIMEOUT = 60
# How often KiCad is looked at (milliseconds), and how long it may stay without a window before
# kimport closes even if its process goes on (seconds).
KICAD_CHECK = 200
KICAD_GONE = 5
# How often KiCad is asked which project is open (milliseconds).
PROJECT_CHECK = 2000
STEPS = ("Libraries", "Import", "Standardize", "Review")
LIBRARIES, IMPORT, STANDARDIZE, REVIEW = range(4)
# KiCad 10 reads the library tables when it starts or opens the project, and writes its own
# list over them from "Manage Libraries". There is no API to reload them.
RESTART_NOTE = ("⚠ Restart KiCad to see the change in its libraries (for a local library, closing "
                "and reopening the project is enough). Until then, do not click OK in \"Manage "
                "Libraries\": KiCad would write its old list back.")


class MainFrame(wx.Frame):
    def __init__(self, native_dark: bool = False):
        THEME["native"] = native_dark              # before any control is built
        super().__init__(None, title=f"kimport {__version__} - Import components into KiCad"
                                     f"{checkout.title_note()}")
        self.SetIcons(app_icons())
        project = api.launch_project_dir()         # kimport follows the project open in KiCad
        self.session = Session(first_settings(project))
        self.collector = Collector()               # before the threads
        # Writes and analyses: one at a time, in order.
        self.worker = Worker(on_change=self.update_buttons)
        self.fix_worker = Worker()                 # fixes ticked by the user: in order too
        self.preview_worker = Worker(threads=2)    # drawings: never wait behind an import
        self.search_worker = Worker(threads=4)     # searches and downloads
        self.project_worker = Worker()             # waits for KiCad, when a dialog is open there
        self.kicad_project = str(project or "")    # the last one that KiCad had open
        self.keep_project = False                  # the user does not want to follow KiCad to it
        self._fetching: Set[Found] = set()         # results being downloaded
        self._search_note = ""                     # what was done with a result, for the log
        self._look_later = False                   # asked while kimport was writing
        self._keeping = 0                          # versions being kept, without the user asking
        self._looking = False                      # at the active library, for outside changes
        self._new_sources = False                  # the user changed where to search
        self.previewer = Previewer(self.session.kicad_cli())
        self.session.on_plan_dropped = self.previewer.forget
        self.watcher = None
        self.page = -1

        panel = wx.Panel(self)
        v = wx.BoxSizer(wx.VERTICAL)
        top = wx.BoxSizer(wx.HORIZONTAL)
        self.steps = StepBar(panel, STEPS, self.go)
        top.Add(self.steps, 1, wx.EXPAND | wx.RIGHT, 12)
        self.activity = ActivityIndicator(panel)  # turns while kimport works
        top.Add(self.activity, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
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
        self.restart = Banner(panel)           # KiCad must be restarted
        self.project_note = Banner(panel, behind=self.restart)     # KiCad has another project
        self.banner = Banner(panel, behind=self.project_note)      # last message or question
        for banner in (self.restart, self.project_note, self.banner):
            v.Add(banner, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self.book = wx.Simplebook(panel)
        self.libraries_page = LibrariesPage(self.book, self.session, self,
                                            on_next=lambda: self.go(IMPORT))
        self.import_page = ImportPage(self.book, self.session, self,
                                      on_next=lambda: self.go(STANDARDIZE))
        self.standardize_page = StandardizePage(self.book, self.session, self,
                                                on_next=lambda: self.go(REVIEW))
        self.review_page = ReviewPage(self.book, self.session, self)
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
        pid = kicad_pid()                      # closes together with KiCad
        self.kicad = KicadProcess(pid) if pid else None
        self.kicad_seen = False                # a window of KiCad was found
        self.kicad_gone = 0.0                  # when its last window went away
        self.kicad_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self.on_kicad_timer, self.kicad_timer)
        if self.kicad:
            self.kicad_timer.Start(KICAD_CHECK)
        self.project_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda e: self.watch_project(), self.project_timer)
        if api.from_kicad():
            self.project_timer.Start(PROJECT_CHECK)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_ACTIVATE, self.on_activate)
        self.activity.watch(self.tasks)
        self.reload()
        fit_on_screen(self, 1060, 760)
        self.go(IMPORT if self.configured else LIBRARIES)
        if self.session.cfg.problem:
            self.tell("⚠ " + self.session.cfg.problem)
        missing = self.session.missing_job()       # archives of the last time
        if missing is not None:
            self.search_worker.submit(missing, self._archives_checked,
                                      label="Looking for the archives…")

    # ================================================================ display
    @property
    def configured(self) -> bool:
        return self.session.cfg.configured

    @property
    def busy(self) -> bool:
        """A write or an analysis is running or queued."""
        return self.worker.busy or self.session.updating

    def tasks(self) -> List[str]:
        """What kimport is doing in the background, for the animated sign."""
        labels = (self.worker.activity() + self.search_worker.activity()
                  + self.fix_worker.activity())
        if self.session.updating and not self.fix_worker.activity():
            labels.append("Standardizing…")
        return labels + self.preview_worker.activity()

    def tell(self, text: str) -> None:
        """Message at the top of the window."""
        self.banner.show(text)

    def ask(self, text: str, actions) -> None:
        """Question at the top of the window. ``actions``: (label, what to do or None).
        It goes away when the page changes or when ``drop_question`` is called."""
        self.banner.show(text, actions)

    def drop_question(self) -> None:
        self.banner.hide()

    def reload(self) -> None:
        """Read the histories and the libraries again, then redraw everything."""
        session = self.session
        session.reload()
        if session.history_error:
            self.import_page.say(session.history_error)
        self.lib_choice.SetItems(session.cfg.names())
        self.lib_choice.SetStringSelection(session.active_name())
        set_enabled(self.lib_choice, self.configured)
        cli = session.kicad_cli().available
        self.notice.SetLabel("" if cli else "⚠ kicad-cli not found: legacy formats cannot be "
                                            "converted and there is no preview")
        self.notice.Show(not cli)
        self.refresh()

    def refresh(self) -> None:
        """Redraw the page in front. The others are redrawn when they are opened: results
        come from the background while the user works, so this must stay quick."""
        if self.page == LIBRARIES:
            self.libraries_page.update_buttons()
        elif self.page >= 0:
            self.book.GetPage(self.page).refresh()
        self._update_steps()

    def update_buttons(self) -> None:
        """A background task was added or has ended: some buttons depend on it."""
        if self.page in (LIBRARIES, IMPORT, REVIEW):
            self.book.GetPage(self.page).update_buttons()
        if self._look_later or (self.page == REVIEW
                                and self.session.active_name() not in self.session.looks):
            self.look()                            # kimport was writing, or has just written

    def _update_steps(self) -> None:
        name = self.session.active_name()
        count = self.session.changes.count(name) if name else 0
        conflicts = self.session.conflicts()
        self.steps.set_badge(REVIEW, f"⚠ {conflicts}" if conflicts else str(count) if count
                             else "")
        new = sum(1 for r in self.session.rows if r.status == catalog.PENDING)
        self.steps.set_badge(IMPORT, str(new) if new else "")
        preparing = len(self.session.preparing())
        self.steps.set_badge(STANDARDIZE, str(preparing) if preparing else "")
        self.steps.set_badge(LIBRARIES, "!" if not self.configured else "")

    # ================================================================ steps
    def go(self, index: int) -> None:
        if index == self.page:
            return
        self.drop_question()
        if self.page == LIBRARIES and self.libraries_page.dirty and self.configured:
            self.ask("The library settings have unsaved changes.", (
                ("Save and continue",
                 lambda: self.libraries_page.save(then=lambda: self.go(index))),
                ("Discard them", lambda: self._discard_settings(index)),
                ("Stay here", None)))
            return
        if index != LIBRARIES and not self.configured:
            self.tell("Configure a library first, then click Save.")
            index = LIBRARIES
            if self.page == index:
                return
        if self.page == STANDARDIZE:
            self.standardize_page.close_settings()
        elif self.page == LIBRARIES:
            self.libraries_page.close_detect()
        elif self.page == IMPORT:
            self.import_page.close_sources(leaving=True)
        elif self.page == REVIEW:
            self.review_page.close_history()
        self.page = index
        self.book.ChangeSelection(index)
        self.steps.select(index)
        self.refresh()
        if index == REVIEW:
            self.look()
        self.measure()

    def _discard_settings(self, index: int) -> None:
        self.libraries_page.load(self.session.cfg)
        self.go(index)

    # ================================================================ step 1: settings
    def measure(self) -> None:
        """Show the room taken by each library, in the Libraries step."""
        project = self.session.cfg.project_dir

        def show(ok: bool, res) -> None:
            if ok and project == self.session.cfg.project_dir:
                self.libraries_page.show_sizes(res)

        if self.page == LIBRARIES and self.configured:
            self.search_worker.submit(self.session.sizes_job(), show)

    def watch_project(self) -> None:
        """Ask KiCad which project it has open: the user may have changed it there. One question
        at a time."""
        if api.from_kicad() and not self.project_worker.busy:
            self.project_worker.submit(self._project_job(api.ask_project_dir), self._project_seen)

    def _project_job(self, ask) -> Callable[[], Optional[Path]]:
        current, pid = self.kicad_project, self.kicad.pid if self.kicad else None
        return lambda: ask(current, pid)

    def _project_seen(self, ok: bool, res) -> None:
        if ok and res is not None and not same_folder(str(res), self.kicad_project):
            first, self.kicad_project = not self.kicad_project, str(res)
            self.keep_project = False
            if first:                              # KiCad had none when it launched kimport
                self.libraries_page.choose_project(self.kicad_project)
        self._note_project()

    def _note_project(self) -> None:
        """Invite the user to follow KiCad to its project, unless they said no."""
        now, here = self.kicad_project, self.session.cfg.project_dir
        if not now or self.keep_project or same_folder(now, here) or same_folder(
                now, self.libraries_page.project.GetPath()):
            self.project_note.hide()
            return
        text = (f"KiCad has another project open now: {now}\n"
                f"kimport is still on {here or 'no project'}.")
        if not self.project_note.open or text != self.project_note.text:
            self.project_note.show(text, (
                ("Switch to this project", lambda: self.libraries_page.choose_project(now)),
                ("Stay here", self._stay)))

    def _stay(self) -> None:
        """Until KiCad opens another project again."""
        self.keep_project = True
        self.libraries_page.stay()
        self._note_project()

    def find_project(self) -> None:
        """Ask KiCad which project is open now, and open it here."""
        def found(ok: bool, res) -> None:
            if ok and res is not None:
                self.libraries_page.choose_project(str(res))
            else:
                self.tell("No open project found: kimport must be started from the PCB editor or "
                          "the schematic editor. Choose the folder manually.")

        self.search_worker.submit(self._project_job(api.open_project_dir), found, label="Asking KiCad…")

    def open_project(self, folder: str) -> None:
        """Work in another project, with its own libraries. Asks first if something would be
        lost."""
        page, session = self.libraries_page, self.session
        waiting = session.changes.count()
        stay = ("Stay in this project", self._stay)
        if self.busy:
            page.stay()
            self.tell("A task is running. Choose the project again when it has finished.")
        elif page.unsaved:
            self.ask("The library settings of this project have unsaved changes.", (
                ("Save and continue", lambda: self._save_then_open(folder)),
                ("Discard them", lambda: self._discard_then_open(folder)), stay))
        elif waiting:
            self.ask(f"{waiting} change{'s' if waiting > 1 else ''} not applied yet (see Review) "
                     "will be dropped if you open another project.",
                     (("Open the project", lambda: self._open_project(folder)), stay))
        else:
            self._open_project(folder)

    def _save_then_open(self, folder: str) -> None:
        self.libraries_page.stay()
        self.libraries_page.save(then=lambda: self.libraries_page.choose_project(folder))

    def _discard_then_open(self, folder: str) -> None:
        self.libraries_page.load(self.session.cfg)
        self.libraries_page.choose_project(folder)

    def _open_project(self, folder: str) -> None:
        self.session.open_project(folder)
        self.drop_question()
        self.review_page.close_history()
        self.review_page.clear_selection()
        self.previewer.forget()
        self.libraries_page.show_sizes({})
        self.libraries_page.load(self.session.cfg)
        self.reload()
        if not self.configured:
            self.go(LIBRARIES)
        self.measure()
        self.keep_project = not same_folder(folder, self.kicad_project)     # the user chose
        self._note_project()

    def detect_libraries(self, project: Optional[Path], folder: Optional[Path],
                         show: Callable[[bool, object], None]) -> None:
        """Look for the libraries that the user has. They may be on a slow network."""
        self.search_worker.submit(self.session.detect_job(project, folder), show,
                                  label="Looking for your libraries…")

    def on_settings_saved(self, tables_changed: bool) -> None:
        self.session.settings_saved(Config.load())
        self.previewer.cli = self.session.kicad_cli()
        self.previewer.forget()
        self.libraries_page.load(self.session.cfg)
        self.reload()
        self.measure()
        if tables_changed:
            self.restart.show(RESTART_NOTE)

    def on_switch_library(self, _):
        self.session.switch_library(self.lib_choice.GetStringSelection())
        self.review_page.close_history()
        self.review_page.clear_selection()
        self.refresh()
        self.look()

    def ensure_registered(self, lib: Library) -> None:
        """A library that receives a component must be in KiCad the way its profile
        asks: register it there if that is not done yet."""
        if not lib.profile.kicad or registration.is_registered(lib):
            return
        try:
            registration.register(lib)
        except (OSError, ValueError) as e:
            self.tell(f"⚠ Cannot add {lib.name} to KiCad: {e}")
            return
        self.restart.show(f"The library {lib.name} was added to KiCad.\n" + RESTART_NOTE)

    # ================================================================ step 2: archives
    def add_archives(self, paths: List[Path]) -> None:
        if not self.configured:
            self.tell("Configure a library first, then click Save.")
            return
        jobs = self.session.add_archives(paths)
        for row, job in jobs:
            self.worker.submit(job, lambda ok, res, r=row: self._analyzed(r, ok, res),
                               label=f"Analysing {row.archive}…")
        if jobs:
            names = ", ".join(p.name for p in paths[:3]) + ("…" if len(paths) > 3 else "")
            self.import_page.say(f"Analysing {names}…")
            self.import_page.refresh(select=[row for row, _ in jobs])
            self._update_steps()

    def _archives_checked(self, ok: bool, res) -> None:
        """The archives of the last time were looked for on the disk."""
        todo = self.session.checked(res) if ok else []
        if todo and self.configured:
            self.add_archives(todo)
        self.refresh()

    def _analyzed(self, row: ArchiveRow, ok: bool, res) -> None:
        row = self.session.analyzed(row, ok, res)
        if row is None:
            return
        self.import_page.refresh()
        if self.import_page.selected() == [row]:
            self.import_page.show_detail()
        self._update_steps()

    def stage(self, rows: List[ArchiveRow], show: bool = True) -> None:
        """Prepare the import of ``rows`` into the active library, then open the
        Standardize step (if ``show``). Nothing is written."""
        jobs, notes = self.session.prepare(rows)
        for row, library, job in jobs:
            self.worker.submit(job, lambda ok, res, r=row, n=library: self._prepared(r, n, ok, res),
                               label=f"Preparing {row.reference or row.archive}…")
        self.standardize_page.say("\n".join(notes))
        if show:
            self.go(STANDARDIZE)
        else:
            self.refresh()

    def _prepared(self, row: ArchiveRow, library: str, ok: bool, res) -> None:
        error = self.session.prepared(row, library, ok, res)
        if error:
            self.standardize_page.say(error)
        self.refresh()

    def forget_rows(self, rows: List[ArchiveRow]) -> None:
        if any(r.entries for r in rows) and not ask(
                self, f"Forget {len(rows)} archive(s)?\n\nThey disappear from this list and "
                      f"kimport no longer tracks them. Their files stay in the libraries "
                      f"(remove them in the Review step).", "Forget",
                yes="Forget", no="Cancel"):
            return
        self.session.forget(rows)
        self.import_page.say("")
        self.reload()

    # ---------------------------------------------------------------- search
    def search(self, text: str) -> None:
        self._search_note = ""
        for request, source, job in self.session.finder.start(text):
            self.search_worker.submit(job, lambda ok, res, r=request, s=source:
                                      self._searched(r, s, ok, res),
                                      label=f"Searching {source}…")
        self._show_search()

    def _searched(self, request: int, source: str, ok: bool, res) -> None:
        if self.session.finder.received(request, source, ok, res):
            self._show_search()

    def _show_search(self) -> None:
        if self.import_page.results.IsShown():
            self.import_page.results.refresh()
            self.import_page.say("\n".join(filter(None, (self.session.finder.summary(),
                                                         self._search_note))))

    def _say_search(self, text: str) -> None:
        """Last line of the log, under the state of the search."""
        self._search_note = text
        if self.import_page.results.IsShown():
            self._show_search()
        else:
            self.import_page.say(text)

    def set_source(self, source: str, on: bool) -> None:
        self.session.set_source(source, on)
        self._sources_changed()

    def add_search_folder(self, path: str) -> str:
        """Returns why it is refused, if it is."""
        return self._sources_changed(self.session.add_search_folder(path))

    def change_search_folder(self, old: str, path: str) -> str:
        """Returns why it is refused, if it is."""
        return self._sources_changed(self.session.change_search_folder(old, path))

    def remove_search_folder(self, path: str) -> None:
        self.session.remove_search_folder(path)
        self._sources_changed()

    def _sources_changed(self, problem: str = "") -> str:
        if not problem:
            self._new_sources = True
            self.libraries_page.load(self.session.cfg)  # it edits a copy of the settings
        return problem

    def sources_closed(self) -> None:
        """Search again, once, if the user changed something."""
        changed, self._new_sources = self._new_sources, False
        if changed and self.import_page.results.IsShown():
            self.search(self.session.finder.text)

    def describe_source(self, path: str, show: Callable[[str, bool], None]) -> None:
        """What a folder of libraries holds. It may be on a slow network."""
        self.search_worker.submit(self.session.finder.describe_job(path),
                                  lambda ok, res: show(str(res), ok),
                                  label="Reading a folder of libraries…")

    def fetching(self, found: Found) -> bool:
        return found in self._fetching

    def add_found(self, found: Found) -> None:
        """Make an archive of a result and add it to the list of archives."""
        self._get(found, "Download and add", import_it=False)

    def import_found(self, found: Found) -> None:
        """Import a result of the search into the active library, up to the Standardize step."""
        row = (self.session.library_row(found) if found.source == LIBRARY
               else self.session.archive_row(found))
        if row is None:
            self._get(found, "Download and import", import_it=True)
        elif not row.busy:
            self.stage([row])

    def _get(self, found: Found, label: str, import_it: bool) -> None:
        if self.session.finder.needs_converter(found):
            self.ask("EasyEDA parts are converted for KiCad by easyeda2kicad, a separate free "
                     "program (AGPL-3.0 licence). kimport can download it once from PyPI, the "
                     "Python package site (70 kB). The models keep the terms of EasyEDA: read them "
                     f"before you use one in a commercial product, {TERMS}", (
                         (label, lambda: self._fetch(found, import_it, install=True)),
                         ("Cancel", None)))
        else:
            self._fetch(found, import_it)

    def _fetch(self, found: Found, import_it: bool, install: bool = False) -> None:
        self._fetching.add(found)
        where = {EASYEDA: "EasyEDA", KICAD: "the libraries of KiCad"}.get(found.source,
                                                                         found.origin)
        self._say_search(f"Getting {found.reference} from {where}…")
        self.search_worker.submit(self.session.finder.fetch_job(found, install),
                                  lambda ok, res: self._fetched(found, import_it, ok, res),
                                  label=f"Getting {found.reference}…")

    def _fetched(self, found: Found, import_it: bool, ok: bool, res) -> None:
        self._fetching.discard(found)
        if not ok:
            self._say_search(f"{ERROR_MARK}{found.reference}: {res}")
        elif self.configured:
            for row, job in self.session.add_archives([res]):
                self.worker.submit(job, lambda ok, res, r=row:
                                   self._found_analyzed(r, import_it, ok, res),
                                   label=f"Analysing {row.archive}…")
        self.refresh()

    def _found_analyzed(self, row: ArchiveRow, import_it: bool, ok: bool, res) -> None:
        """The archive of a result was analysed. The user may be busy in another step."""
        row = self.session.analyzed(row, ok, res)
        if row is None:
            return
        if row.error:
            self._say_search(row.error)
        elif import_it:
            self.stage([row], show=self.page == IMPORT)
            return
        else:
            self._say_search(f"✓ {row.reference} was added to the archives")
        self.refresh()

    def open_page(self, address: str) -> None:
        self.search_worker.submit(lambda: open_page(address), self._opened,
                                  label="Opening the page…")

    def _opened(self, ok: bool, res) -> None:
        if not ok or not res:
            self._say_search(f"{ERROR_MARK}Cannot open it")

    def open_site(self, site: Site, text: str) -> None:
        """The user downloads the archive in the browser, kimport waits for it."""
        if self.watcher is None:
            self.import_page.watch.SetValue(True)
            self.set_watching(True)                # its message is replaced below
        self._say_search(f"{site.name} opens in the browser. {site.hint}: kimport watches "
                         + ", ".join(self.session.cfg.watch_dirs)
                         + " and adds the archive to the list")
        self.open_page(site.url(text))

    def set_watching(self, on: bool) -> None:
        if on:
            dirs = [Path(d) for d in self.session.cfg.watch_dirs]
            self.watcher = DownloadWatcher(dirs, self.session.cfg.watch_pattern)
            self.timer.Start(1500)
            self.import_page.say("Watching: " + ", ".join(map(str, dirs)))
        else:
            self.timer.Stop()
            self.watcher = None

    def on_timer(self, _):
        if self.watcher:
            new = self.watcher.poll()
            if new:
                self.import_page.show_archives()
                self.add_archives(new)
                self.RequestUserAttention()

    # ================================================================ step 3: standardize
    def choose_standard(self, name: str) -> None:
        self._standard_changed(self.session.choose_standard(name))

    def copy_standard(self) -> None:
        self._standard_changed(self.session.copy_standard())

    def rename_standard(self, name: str) -> str:
        """Returns why it is refused, if it is."""
        error = self.session.rename_standard(name)
        if not error:
            self._standard_changed([])
        return error

    def delete_standard(self) -> None:
        self._standard_changed(self.session.delete_standard())

    def set_value(self, key: str, value) -> None:
        """Change a rule or a setting of the configuration of the active library."""
        self._standard_changed(self.session.set_value(key, value))

    def _standard_changed(self, jobs) -> None:
        self.libraries_page.load(self.session.cfg)      # it edits a copy of the settings
        self._update_fixes(jobs)

    def set_fixes(self, staged: review.StagedImport, fixes: List[standardize.Fix],
                  on: bool) -> None:
        self._update_fixes(self.session.set_fixes(staged, fixes, on))

    def link_footprint(self, staged: review.StagedImport, symbol, footprint) -> None:
        self._update_fixes(self.session.link_footprint(staged, symbol, footprint))

    def leave_out(self, staged: review.StagedImport, footprint, out: bool) -> None:
        self._update_fixes(self.session.leave_out(staged, footprint, out))

    def rename_item(self, staged: review.StagedImport, kind: str, item, name: str) -> str:
        """Returns why it is refused, if it is."""
        error, jobs = self.session.rename_item(staged, kind, item, name)
        if jobs:
            self._update_fixes(jobs)
        return error

    def _update_fixes(self, jobs) -> None:
        for staged, job in jobs:
            self.fix_worker.submit(job, lambda ok, res, s=staged: self._standardized(s, ok, res),
                                   label=f"Standardizing {staged.reference or staged.archive}…")
        self.standardize_page.refresh()

    def _standardized(self, staged: review.StagedImport, ok: bool, res) -> None:
        error = self.session.standardized(staged, ok, res)
        if error:
            self.standardize_page.say(error)
        self.refresh()

    def draw_item(self, plan, kind: str, item, original: bool, view) -> None:
        """Draw a symbol or footprint of a pending import, before or after its fixes."""
        name = standardize.original(plan, item)[0] if original else item.name
        self._draw(view, lambda: self.previewer.staged_item(plan, kind, name, original))

    def draw_model(self, plan, item, original: bool, view) -> None:
        """Draw the 3D model of a pending footprint over its pads."""
        node = standardize.original(plan, item)[1] if original else item.node

        def job():
            solids, place = model.shape_of(plan, item), model.placement_of(node)
            return placement.top_view(solids, geo.pads(node), place) if solids and place else None

        self._draw(view, job, needs_cli=False)

    def model_opener(self, staged, item, original: bool, view):
        """What a click on the drawing of a 3D model does: open the 3D view. None where there is
        nothing to show in 3D (KiCad does not convert the VRML models)."""
        if (item is None or item.model is None or item.model.suffix.lower() == ".wrl"
                or not self.previewer.available or not model_view.available()):
            return None
        return lambda: self.open_model(staged.plan, item, original, view)

    def open_model(self, plan, item, original: bool, view) -> None:
        """Show the 3D model of a pending footprint on its pads, in a window of its own."""
        with model_view.ModelDialog(self, f"{item.model.stem}: {view.caption.split(', ')[-1]}",
                                    view.svg, view.card) as dialog:
            def done(ok, res):
                if dialog:                     # not closed in the meantime
                    dialog.show_scene(res) if ok else dialog.show_error(str(res))

            self.preview_worker.submit(lambda: self.previewer.scene(plan, item, original), done,
                                       label="Preparing the 3D view…")
            dialog.ShowModal()

    def _draw(self, view, job, needs_cli: bool = True) -> None:
        """Run ``job`` in the background, then show the drawing it returns in ``view`` (an
        SvgView). Only the last drawing asked for a view is shown."""
        view.request = request = object()
        if needs_cli and not self.previewer.available:
            view.set_svg(None, "kicad-cli needed")
            return
        if view.svg is None:
            view.set_svg(None, "…")

        def wanted():            # another component may have been selected since
            return job() if view.request is request else None

        def done(ok, res):
            try:
                if view.request is request:
                    view.set_svg(res if ok else None, "" if ok and res else "no preview",
                                 reason="" if ok else str(res))
            except RuntimeError:  # the panel was rebuilt in the meantime
                pass

        self.preview_worker.submit(wanted, done, label="Drawing…")

    # ================================================================ step 4: review
    def on_activate(self, evt) -> None:
        """The user comes back to the window, from KiCad maybe."""
        evt.Skip()
        if evt.GetActive():
            self.look()
            self.watch_project()

    def look(self) -> None:
        """Look if the active library was changed outside kimport, show it, and keep it as a
        version. Not while kimport writes: it is done after."""
        if not self.configured or self._looking:
            return
        self._look_later = self.worker.busy
        if self._look_later:
            return
        self._looking = True
        asked = (self.session.active_name(), self.session.reads)
        self.search_worker.submit(self.session.look_job(),
                                  lambda ok, res: self._looked(asked, ok, res))

    def _looked(self, asked: Tuple[str, int], ok: bool, res) -> None:
        self._looking = False
        if asked != (self.session.active_name(), self.session.reads):
            self.look()                            # another library, or kimport has written
        elif self.worker.busy:
            self._look_later = True
        elif ok and res is not None:
            self.session.looked(res)
            self.refresh()
            if res.outside is not None or not res.begun:
                self._keeping += 1                 # with the writes: one at a time
                self.worker.submit(self.session.keep_job(),
                                   lambda ok, res: self._kept(asked[0], ok, res),
                                   label="Keeping a version of the library…")
            elif self.review_page.history_panel.IsShown():
                self.read_history()
            self.measure()

    def _kept(self, library: str, ok: bool, res) -> None:
        self._keeping -= 1
        if ok:
            self.session.kept(library, res)
            self.refresh()
        else:                                      # it is tried again at the next "Apply"
            self.review_page.say(f"{ERROR_MARK}No version of {library} was kept: {res}")
        if self.review_page.history_panel.IsShown():
            self.read_history()

    def request_preview(self, group: review.Group, part: review.Part, view) -> None:
        """Draw ``part`` in the background, then show it in ``view`` (an SvgView)."""
        lib = self.session.active_library()
        plan = group.staged.plan if group.staged else None
        if plan is not None:
            self._draw(view, lambda: self.previewer.staged_item(plan, part.kind, part.name))
        else:
            self._draw(view, lambda: self.previewer.library_item(lib, part.kind, part.name))

    def unstage(self, staged: List[review.StagedImport]) -> None:
        self.session.unstage(staged)
        self.review_page.clear_selection()
        self.refresh()

    def discard_changes(self, name: str) -> None:
        self.session.discard(name)
        self.review_page.clear_selection()
        self.review_page.say(f"Pending changes of {name} discarded.")
        self.refresh()

    def read_history(self) -> None:
        """Read the versions of the active library. After the current task: it may add one."""
        name = self.session.active_name()
        self.worker.submit(self.session.history_job(),
                           lambda ok, res: self._history_read(name, ok, res),
                           label="Reading the history…")

    def _history_read(self, library: str, ok: bool, res) -> None:
        if not ok:
            self.review_page.say(f"{ERROR_MARK}Cannot read the history of {library}: {res}")
        self.review_page.history_panel.received(library, res if ok else None)

    def undo(self, version: Version, only: Optional[Set[Key]] = None) -> None:
        """What a version did, or what it did to some items, will be undone by "Apply"."""
        self._restore(self.session.undo_job(version, only))

    def go_back(self, version: Version) -> None:
        """The library will be as it was in this version, after "Apply"."""
        self._restore(self.session.go_back_job(version))

    def _restore(self, job) -> None:
        name = self.session.active_name()
        self.review_page.close_history()
        self.review_page.say("Reading the history…")
        self.worker.submit(job, lambda ok, res: self._restored(name, ok, res),
                           label="Reading the history…")

    def _restored(self, library: str, ok: bool, res) -> None:
        if not ok:
            self.review_page.say(f"{ERROR_MARK}Nothing restored: {res}")
            return
        keys = self.session.restored(library, res)
        conflicts = sum(len(p.unresolved()) for p in res.plans)
        lines = ["The changes to make are ready: check them, then click \"Apply\"." if keys
                 else "Nothing to change."]
        if conflicts:
            lines.append(f"⚠ {conflicts} item(s) changed again since: choose what to do for each "
                         f"one.")
        if res.kept:
            lines.append(f"⚠ Not removed, because they changed again since: {', '.join(res.kept)}")
        self.review_page.say("\n".join(lines))
        if keys and library == self.session.active_name():
            self.review_page.show_component(keys[0])
        else:
            self.refresh()

    def forget_versions(self, version: Version) -> None:
        """Delete the versions older than this one, if the user agrees."""
        library, job = self.session.active_name(), self.session.forget_versions_job(version)

        def forget() -> None:
            self.worker.submit(job, lambda ok, res: self._versions_forgotten(library, ok, res),
                               label="Deleting old versions…")

        self.ask(f"Delete the versions of {library} older than version {version.number}? You will "
                 f"not be able to go back to them. The library itself does not change.",
                 (("Delete them", forget), ("Keep them", None)))

    def _versions_forgotten(self, library: str, ok: bool, res) -> None:
        self.review_page.say(f"Old versions of {library} deleted." if ok else
                             f"{ERROR_MARK}Cannot delete the old versions of {library}: {res}")
        if self.review_page.history_panel.IsShown():
            self.review_page.history_panel.open()

    def draw_version(self, tree: Optional[Tree], kind: str, name: str, view) -> None:
        """Draw a symbol or footprint as it was in a version of the active library."""
        versions = self.session.active_library().versions
        self._draw(view, lambda: self.previewer.version_item(versions, tree or {}, kind, name))

    def apply_changes(self) -> None:
        name = self.session.active_name()
        if not name or not self.session.changes.count(name) or self.busy:
            return
        self.ensure_registered(self.session.active_library())
        self.review_page.say(f"Writing the changes to {name}…")
        self.worker.submit(self.session.apply_job(), self._applied,
                           label=f"Writing the changes to {name}…")
        self.review_page.update_buttons()

    def _applied(self, ok: bool, res) -> None:
        if not ok:
            self.review_page.say(f"{ERROR_MARK}Nothing applied: {res}")
            self.review_page.update_buttons()
            return
        self.session.applied(res)
        self.review_page.say(res.text() + ("" if res.errors else (
            "\n\nIn KiCad, reload the libraries (or reopen the editor) to see the changes.")))
        self.review_page.clear_selection()
        self.reload()

    # ================================================================ closing
    def on_kicad_timer(self, _):
        """KiCad closed: close too, without asking. The current task finishes
        (``on_close``), the pending ones are dropped.

        KiCad needs seconds to end after its last window has closed: kimport hides at once,
        and comes back if KiCad does."""
        if not self.kicad.running():
            self._close_with_kicad()
            return
        shown = self.kicad.shown()
        if shown:
            self.kicad_seen = True
            if self.kicad_gone:
                self.kicad_gone = 0.0
                self.Show()
        elif shown is False and self.kicad_seen:
            if not self.kicad_gone:
                self.kicad_gone = time.monotonic()
                self._end_dialogs()
                self.Hide()
            elif time.monotonic() - self.kicad_gone > KICAD_GONE:
                self._close_with_kicad()

    @staticmethod
    def _end_dialogs() -> None:
        for win in wx.GetTopLevelWindows():
            if isinstance(win, wx.Dialog) and win.IsModal():
                win.EndModal(wx.ID_CANCEL)

    def _close_with_kicad(self) -> None:
        self.kicad_timer.Stop()
        self._end_dialogs()
        self.Close(force=True)
        # An open native message box would block the exit: force it, as on_close
        # has already stopped the worker thread.
        wx.CallLater(500, os._exit, 0)

    def on_close(self, evt):
        pending = self.worker.pending - self._keeping    # nobody asked for these
        waiting = self.session.changes.count()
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
        self.project_timer.Stop()
        self.Hide()
        with wx.BusyCursor():
            self.project_worker.shutdown(timeout=0)    # it only waits for an answer
            self.search_worker.shutdown(timeout=1)     # it writes nothing in a library
            self.preview_worker.shutdown(timeout=5)
            self.fix_worker.shutdown(timeout=5)
            self.worker.shutdown(timeout=SHUTDOWN_TIMEOUT)
        self.collector.stop()
        self.session.close()
        self.previewer.close()
        evt.Skip()


def run():
    prepare_process()  # before wx.App: sharp text and taskbar icon
    app = wx.App()
    native_dark = enable_dark_mode(app)
    MainFrame(native_dark).Show()
    app.MainLoop()
