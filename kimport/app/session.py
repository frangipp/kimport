"""State of the window, without the window: settings, archives, pending changes.

The pages read a :class:`Session` and the window changes it. Long operations are not run
here: a method returns the *job* to run in the background, and the matching ``…ed`` method
receives its result (``ok``, then the result or the exception), in the UI thread::

    add_archives -> jobs -> analyzed        an archive becomes a row of the Import step
    prepare      -> jobs -> prepared        a row becomes a pending import, standardized
    set_value, set_fix -> jobs -> standardized    the fixes of a pending import change
    history_job  -> job                     the versions of the library
    undo_job, go_back_job -> job -> restored    what comes back waits for "Apply" too
    apply_job    -> job  -> applied         the pending changes are written

The archives that are in no library yet are kept for the next start (``archive_list.py``):
``missing_job`` -> job -> ``checked`` looks at the ones of the last time.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

from kimport.app import archive_list
from kimport.app.config import Config, same_folder
from kimport.app.finder import Finder
from kimport.importing import catalog, restore, review
from kimport.importing.catalog import ERROR_MARK, ArchiveRow, Entry
from kimport.importing.importer import Importer
from kimport.importing.plan import ImportPlan
from kimport.kicad.env import find_kicad_cli
from kimport.kicad.kicadcli import KicadCli
from kimport.libraries import detect
from kimport.libraries.library import Component, Library, Sizes
from kimport.libraries.versions import Key, Tree, Version
from kimport.search.found import LIBRARY, Found, archive_name
from kimport.standard import engine as standardize
from kimport.standard.rules import BUILT_IN, KIMPORT, Value, Values, clean, free_name

Job = Callable[[], Any]
MISSING = f"{ERROR_MARK}The archive is no longer there: "
Updates = List[Tuple[review.StagedImport, Job]]      # jobs that apply the fixes again


class History(NamedTuple):
    """What the page of the versions shows."""
    versions: List[Version]                        # oldest first
    current: Optional[Version]                     # changes not kept in a version yet
    size: int                                      # bytes on the disk

    @property
    def now(self) -> Tree:
        """What the library holds."""
        return (self.current or self.versions[-1]).tree


class Look(NamedTuple):
    """What was found by looking at a library again: KiCad or the user may have changed it."""
    library: str
    stamp: list
    content: review.LibraryContent
    entries: List[catalog.Entry]                   # history of every library
    outside: Optional[Version]                     # changes made outside kimport, not kept yet
    known: Set[Key]                                # the items that are in a version
    begun: bool                                    # there is a history


def first_settings(project: Optional[Path]) -> Config:
    """The settings when kimport starts, with the libraries of this project: the one open in
    KiCad. None: those of the last time."""
    cfg = Config.load()
    if project is not None and not same_folder(cfg.project_dir, str(project)):
        cfg.open_project(str(project))
        if not cfg.problem:                        # else, do not write over the file
            _save(cfg)
    return cfg


def _save(cfg: Config) -> None:
    try:
        cfg.save()
    except OSError:                                # said at the next "Save"
        pass


class Session:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.entries: List[catalog.Entry] = []     # history of every library
        self.changes = review.ChangeSet()
        self.finder = Finder(cfg)                  # search by part number
        # One per archive. ``reload`` adds those of the histories to the ones of the last time.
        self.rows: List[ArchiveRow] = archive_list.load(self.finder.folder)
        self._kept = archive_list.dump(self.rows)  # what the file of the archives holds
        self.history_error = ""
        # Called with each plan that leaves the change set (its drawings can be dropped).
        self.on_plan_dropped: Callable[[ImportPlan], None] = lambda plan: None
        self._content: Dict[str, review.LibraryContent] = {}
        self.looks: Dict[str, Look] = {}           # library -> the last look at it
        self.outside: Dict[str, Version] = {}      # library -> last changes seen, until "Apply"
        self.reads = 0                             # a look begun before the last one is too old
        self._stale: Set[int] = set()    # pending imports whose conflicts must be checked
        self._updating: Dict[int, int] = {}    # pending import -> updates not received yet

    # ================================================================ libraries
    @property
    def libraries(self) -> Dict[str, Library]:
        return self.cfg.all_libraries()

    def active_name(self) -> str:
        return self.cfg.profile().name if self.cfg.configured else ""

    def active_library(self) -> Optional[Library]:
        return self.cfg.library() if self.cfg.configured else None

    def switch_library(self, name: str) -> None:
        self.cfg.active = name
        self.cfg.save()

    def open_project(self, folder: str) -> None:
        """Work in another project, with its own libraries. The changes waiting for the libraries
        of the former one are dropped: two projects may have a library of the same name."""
        for name in self.changes.libraries():
            self.discard(name)
        self.outside.clear()
        self.cfg.open_project(folder)
        _save(self.cfg)
        self.finder.set_config(self.cfg)
        self.reload()

    def kicad_cli(self) -> KicadCli:
        return KicadCli(find_kicad_cli(self.cfg.kicad_cli))

    @staticmethod
    def detect_job(project_dir: Optional[Path], folder: Optional[Path]) -> Job:
        """Job finding the libraries that the user has in KiCad, or in ``folder``."""
        return lambda: detect.detect(project_dir, folder)

    def importer(self, name: Optional[str] = None) -> Importer:
        return Importer(self.cfg.library(name), self.kicad_cli())

    def content(self, lib: Library) -> review.LibraryContent:
        """What the library holds (read once, until ``reload``)."""
        if lib.name not in self._content:
            self._content[lib.name] = review.LibraryContent.read(lib)
        return self._content[lib.name]

    def review_groups(self) -> List[review.Group]:
        """The active library as it will be once the changes are applied."""
        lib = self.active_library()
        self._check_stale()
        return [] if lib is None else review.build_review(lib, self.entries, self.changes,
                                                          self.content(lib))

    def look_job(self) -> Job:
        """Job that looks if the active library was changed outside kimport. It returns None if
        nothing moved since the last look."""
        lib, libraries = self.active_library(), self.libraries
        last = self.looks.get(lib.name)

        def job() -> Optional[Look]:
            stamp = lib.versions.stamp()
            if last is not None and stamp == last.stamp:
                return None
            content = review.LibraryContent.read(lib)
            content.lost = review.Lost.read(lib)
            return Look(lib.name, stamp, content,
                        catalog.history_entries(libraries), lib.versions.current(),
                        {k for v in lib.versions.all() for k in v.tree}, lib.versions.exist())

        return job

    def keep_job(self) -> Job:
        """Job keeping as a version what was changed outside kimport in the active library. It
        writes in ``.kimport`` only."""
        return self.active_library().versions.keep_outside

    def kept(self, library: str, version: Optional[Version]) -> None:
        """The changes made outside kimport are in a version."""
        look = self.looks.get(library)
        if look is not None:
            self.looks[library] = look._replace(outside=None, begun=True)
        if version is not None:
            self.outside[library] = version

    def sizes_job(self) -> Job:
        """Job measuring every library: name -> its sizes. One that cannot be read is left
        out."""
        libraries = self.libraries

        def job() -> Dict[str, Sizes]:
            out = {}
            for name, lib in libraries.items():
                try:
                    out[name] = lib.sizes()
                except (OSError, ValueError):
                    continue
            return out

        return job

    def looked(self, look: Look) -> None:
        """The library was changed: show it as it is now."""
        self.reload(look.entries)
        self._content[look.library] = look.content
        self.looks[look.library] = look
        self._stale.update(s.id for s in self.changes.imports_for(look.library))

    def reload(self, entries: Optional[List[catalog.Entry]] = None) -> None:
        """Read the histories (unless ``entries`` are given) and the libraries again. What is
        known of the archives of this session (analysis, task in progress, pending import) is
        kept."""
        self._content.clear()
        self.looks.clear()
        self.reads += 1
        self.history_error = ""
        try:
            self.entries = catalog.history_entries(self.libraries) if entries is None else entries
        except (OSError, ValueError) as e:
            self.entries = []
            self.history_error = f"{ERROR_MARK}Unreadable history: {e}"
        old = {r.key: r for r in self.rows}
        rows = catalog.archive_rows(self.entries)
        for r in rows:
            prev = old.pop(r.key, None)
            if prev is not None:
                r.plan, r.staged, r.task, r.error, r.analysis = (
                    prev.plan, prev.staged, prev.task, prev.error, prev.analysis)
                r.archive_path = prev.archive_path or r.archive_path
        for prev in old.values():                  # added in this session, not imported yet
            if (prev.plan is not None or prev.busy or prev.error or prev.staged
                    or (prev.archive_path and not prev.entries)):
                prev.entries = []
                rows.append(prev)
        self.rows = rows

    def settings_saved(self, cfg: Config) -> None:
        """New settings: the changes waiting for a library that is gone are dropped."""
        self.cfg = cfg
        self.finder.set_config(cfg)
        for name in self.changes.libraries():
            if name not in cfg.names():
                self.discard(name)
        self.reload()

    # ================================================================ archives
    def keep_archives(self) -> None:
        """Write the list of the archives for the next start, if it has changed."""
        text = archive_list.dump(self.rows)
        if text == self._kept:
            return
        try:
            archive_list.save(self.finder.folder, text)
            self._kept = text
        except OSError:                            # tried again at the next change
            pass

    def missing_job(self) -> Optional[Job]:
        """Job that looks for the archives of the last time (None if there are none): they may
        be on a slow drive. It returns the paths where there is nothing any more."""
        paths = [r.archive_path for r in archive_list.to_keep(self.rows)]
        return (lambda: [p for p in paths if not os.path.exists(p)]) if paths else None

    def checked(self, missing: List[str]) -> List[Path]:
        """Returns the archives still to analyse: kimport was closed before it could."""
        out = []
        for r in archive_list.to_keep(self.rows):
            if r.busy or r.plan is not None or r.staged:    # the user was faster
                continue
            if r.archive_path in missing:
                r.error = f"{MISSING}{r.archive_path}"
                continue
            if r.error.startswith(MISSING):        # it is back
                r.error = ""
            if not r.analysis and not r.error:
                out.append(Path(r.archive_path))
        return out

    def add_archives(self, paths: List[Path]) -> List[Tuple[ArchiveRow, Job]]:
        """Rows for these archives or folders, each with the job that analyses it."""
        imp, out = self.importer(), []
        for p in paths:
            row = next((r for r in self.rows if r.archive_path and Path(r.archive_path) == p),
                       None) or next((r for r in self.rows if r.key[0] == p.name.lower()), None)
            if row is None:
                row = ArchiveRow(archive=p.name)
                self.rows.append(row)
            elif row.busy:
                continue
            row.archive_path, row.task, row.error = str(p), catalog.ANALYZING, ""
            out.append((row, lambda p=p: imp.analyze(p)))
        self.keep_archives()
        return out

    def analyzed(self, row: ArchiveRow, ok: bool, res) -> Optional[ArchiveRow]:
        """Returns the row that shows the result (None if it was forgotten meanwhile)."""
        current = self._current(row)
        if current is None:
            if ok:
                res.cleanup()
            return None
        row = current
        row.task = ""
        if not ok:
            row.error = f"{ERROR_MARK}{row.archive}: {res}"
            return row
        row.set_plan(res)
        # Same archive as a row of the history (found once the reference is known).
        twin = next((r for r in self.rows if r is not row and r.key == row.key), None)
        if twin is None:
            return row
        twin.set_plan(row.plan)
        twin.archive_path = row.archive_path
        self.rows = [r for r in self.rows if r is not row]
        return twin

    def can_import(self, found: Found) -> bool:
        """A result of the search is not in the active library already."""
        return self.cfg.configured and not (found.source == LIBRARY
                                            and found.origin == self.active_name())

    def archive_row(self, found: Found) -> Optional[ArchiveRow]:
        """Row of the archive made from a result, if there is one already."""
        if found.source == LIBRARY:
            return None
        name = archive_name(found)
        row = next((r for r in self.rows if r.archive == name and not r.error
                    and (r.busy or r.available)), None)
        if row is None or row.busy or not found.date:
            return row
        try:                                       # the user may have changed the library since
            return row if Path(row.archive_path).stat().st_mtime >= found.date else None
        except (OSError, TypeError):
            return None

    def library_row(self, found: Found) -> ArchiveRow:
        """Row for a result that is in another library, to copy it from there."""
        old = catalog.find(self.entries, found.reference, found.origin)
        row = next((r for r in self.rows if old is not None and old in r.entries), None)
        if row is None:
            row = ArchiveRow(archive=found.reference, reference=found.reference, entries=[
                Entry(archive=found.reference, reference=found.reference, library=found.origin,
                      component=self.finder.component(found))])
            self.rows.append(row)
        return row

    # ================================================================ sources of the search
    def set_source(self, source: str, on: bool) -> None:
        self.cfg.set_source(source, on)
        self.cfg.save()

    def add_search_folder(self, path: str) -> str:
        """Returns why it is refused, if it is."""
        return self.cfg.add_search_folder(path) or self._saved()

    def change_search_folder(self, old: str, path: str) -> str:
        """Returns why it is refused, if it is."""
        return self.cfg.change_search_folder(old, path) or self._saved()

    def _saved(self) -> str:
        self.cfg.save()
        return ""

    def remove_search_folder(self, folder: str) -> None:
        """The folder is no longer searched. Its files are not touched."""
        self.cfg.search_folders.pop(folder, None)
        self.cfg.save()

    def _current(self, row: ArchiveRow) -> Optional[ArchiveRow]:
        """The row now standing for ``row``: ``reload`` builds new ones."""
        return next((r for r in self.rows if r is row), None) or next(
            (r for r in self.rows if r.busy and r.key == row.key), None)

    def forget(self, rows: List[ArchiveRow]) -> None:
        """Stop tracking these archives; the files stay in the libraries."""
        libs = self.libraries
        for r in rows:
            for e in r.entries:
                catalog.forget(e, libs)
            r.discard_plan()
            self.unstage([s for s in self.changes.imports if self._row_of(s) is r])
        self.rows = [r for r in self.rows if all(r is not x for x in rows)]
        self.reload()
        self.keep_archives()

    # ================================================================ pending changes
    def prepare(self, rows: List[ArchiveRow]) -> Tuple[List[Tuple[ArchiveRow, str, Job]], List[str]]:
        """Jobs (row, library, job) preparing the import of ``rows`` into the active
        library, and what to tell the user about the rows left out."""
        name, libs, imp = self.active_name(), self.libraries, self.importer()
        options = self.cfg.standard(self.cfg.profile())
        jobs, notes = [], []
        for row in rows:
            if row.busy or row.error or not row.available:
                continue
            if name in row.staged:
                notes.append(f"{row.reference or row.archive} is already waiting in the review.")
                continue
            plan, row.plan = row.plan, None        # the pending import takes the analysis over
            row.task = catalog.PREPARING

            def job(plan=plan, row=row):
                if plan is None:
                    plan = catalog.plan_for(row, imp, libs)
                try:
                    standardize.standardize(plan, options)
                    imp.check_conflicts(plan)      # the active library may have changed
                except Exception:
                    plan.cleanup()
                    raise
                return plan

            jobs.append((row, name, job))
        return jobs, notes

    def prepared(self, row: ArchiveRow, library: str, ok: bool, res) -> str:
        """Returns the error to show, if any."""
        current = self._current(row)
        if current is not None:
            current.task = ""
        if not ok:
            error = f"{ERROR_MARK}{row.reference or row.archive}: {res}"
            if current is not None:
                current.error = error
            return error
        if current is None or library not in self.cfg.names():
            res.cleanup()
            return ""
        staged = review.StagedImport(library, res, current.archive)
        self.changes.stage(staged)
        options = self.cfg.standard(self.cfg.profile(library))
        if res.standard is None or res.standard.options != options:
            standardize.standardize(res, options)  # the rules have changed meanwhile
            self._stale.add(staged.id)
        current.staged.append(library)
        current.reference = current.reference or res.reference
        return ""

    # ================================================================ standardization
    def staged(self) -> List[review.StagedImport]:
        """Imports waiting for the active library."""
        return self.changes.imports_for(self.active_name()) if self.cfg.configured else []

    def to_standardize(self) -> List[review.StagedImport]:
        """The same, without what comes back from a version: that stays as it was."""
        return [s for s in self.staged() if not s.plan.from_version]

    def standard_name(self) -> str:
        """Configuration that the active library follows."""
        return self.cfg.standard_of(self.cfg.profile()) if self.cfg.configured else KIMPORT

    def standard_values(self) -> Values:
        return self.cfg.standard(self.cfg.profile()) if self.cfg.configured else dict(
            BUILT_IN[KIMPORT])

    def standard_can_change(self) -> bool:
        """The built-in configurations stay as they are."""
        return self.standard_name() not in BUILT_IN

    def choose_standard(self, name: str) -> Updates:
        """The active library follows another configuration."""
        self.cfg.profile().standard = name
        return self._standard_changed([self.active_name()])

    def copy_standard(self) -> Updates:
        """A configuration of the user, that starts as a copy of the current one."""
        name = free_name("My configuration" if self.standard_name() in BUILT_IN
                         else self.standard_name(), self.cfg.standard_names())
        self.cfg.standards[name] = self.standard_values()
        return self.choose_standard(name)

    def rename_standard(self, name: str) -> str:
        """Returns why it is refused, if it is."""
        old, name = self.standard_name(), name.strip()
        if name == old or old in BUILT_IN:
            return ""
        if not name:
            return "a configuration needs a name"
        if name.lower() in (n.lower() for n in self.cfg.standard_names() if n != old):
            return f"there is already a configuration named {name}"
        self.cfg.standards[name] = self.cfg.standards.pop(old)
        for p in self.cfg.every_profile():
            if p.standard == old:
                p.standard = name
        self.cfg.save()
        return ""

    def delete_standard(self) -> Updates:
        """The libraries that followed it go back to the default one."""
        old = self.standard_name()
        users = [p.name for p in self.cfg.libraries if p.standard == old]
        self.cfg.standards.pop(old, None)
        for p in self.cfg.every_profile():
            if p.standard == old:
                p.standard = KIMPORT
        return self._standard_changed(users)

    def set_value(self, key: str, value: Value) -> Updates:
        """Change a rule or a setting of the current configuration, for every library that
        follows it."""
        name = self.standard_name()
        if name in BUILT_IN:
            raise ValueError(f"{name} is built in")
        self.cfg.standards[name] = clean({**self.cfg.standards[name], key: value})
        return self._standard_changed([p.name for p in self.cfg.libraries if p.standard == name])

    def _standard_changed(self, libraries: List[str]) -> Updates:
        self.cfg.save()
        return [self._standardize(s) for s in self.changes.imports
                if s.library in libraries and not s.plan.from_version]

    def set_fixes(self, staged: review.StagedImport, fixes: List[standardize.Fix], on: bool
                  ) -> Updates:
        """Apply or leave out some fixes of a pending import."""
        staged.plan.standard.choices.update({f.key: on for f in fixes})
        return [self._standardize(staged)]

    def rename_item(self, staged: review.StagedImport, kind: str, item, name: str
                    ) -> Tuple[str, Updates]:
        """Change the name of a symbol, a footprint or a 3D file of a pending import. Returns
        why it is refused, if it is, and what is left to do."""
        if name.strip() == standardize.name_of(kind, item):
            return "", []
        error = standardize.rename(staged.plan, kind, item, name)
        return error, [] if error else [self._standardize(staged)]

    def link_footprint(self, staged: review.StagedImport, symbol, footprint) -> Updates:
        """Another footprint for a symbol of a pending import."""
        standardize.link(staged.plan, symbol, footprint)
        return [self._standardize(staged)]

    def leave_out(self, staged: review.StagedImport, footprint, out: bool) -> Updates:
        """Import a footprint or not, when a pending import has several."""
        return [self._standardize(staged)] if standardize.leave_out(
            staged.plan, footprint, out) else []

    def _standardize(self, staged: review.StagedImport) -> Tuple[review.StagedImport, Job]:
        options = self.cfg.standard(self.cfg.profile(staged.library))
        self._updating[staged.id] = self._updating.get(staged.id, 0) + 1
        return staged, lambda: standardize.compute(staged.plan, options)

    def standardized(self, staged: review.StagedImport, ok: bool, res) -> str:
        """Returns the error to show, if any."""
        left = self._updating.pop(staged.id, 0) - 1
        if left > 0:
            self._updating[staged.id] = left       # a newer result is on its way
            return ""
        if not ok:
            return f"{ERROR_MARK}{staged.reference or staged.archive}: {res}"
        if left == 0:
            standardize.commit(staged.plan, res)
            self._stale.add(staged.id)
        return ""

    @property
    def updating(self) -> bool:
        """Fixes are being applied to a pending import: not the time to write it."""
        return bool(self._updating)

    def _check_stale(self) -> None:
        """Compare with the library again the imports changed since the last time. Not at each
        tick in the Standardize step: this reads the library."""
        for s in self.staged():
            if s.id in self._stale:
                self.importer().check_conflicts(s.plan)
                self._stale.discard(s.id)

    def preparing(self) -> List[ArchiveRow]:
        return [r for r in self.rows if r.task == catalog.PREPARING]

    def conflicts(self) -> int:
        """Items of the active library that wait for a choice."""
        return sum(len(s.plan.unresolved()) for s in self.staged())

    def _row_of(self, staged: review.StagedImport) -> Optional[ArchiveRow]:
        return next((r for r in self.rows if r.archive == staged.archive
                     and staged.library in r.staged
                     and (not r.reference or r.reference == staged.reference)), None)

    def unstage(self, staged: List[review.StagedImport]) -> None:
        for s in staged:
            row = self._row_of(s)
            if row is not None:
                row.staged.remove(s.library)
            self._updating.pop(s.id, None)
            self.on_plan_dropped(s.plan)
            self.changes.unstage(s)

    def discard(self, library: str) -> None:
        """Drop every pending change of a library."""
        self.unstage(self.changes.imports_for(library))
        self.changes.clear(library)
        for r in self.rows:
            if library in r.staged:
                r.staged.remove(library)

    # ================================================================ versions
    def has_history(self) -> bool:
        """The active library holds something, or has versions: they can be shown."""
        lib = self.active_library()
        return lib is not None and (lib.sym_file.exists() or lib.versions.exist())

    def history_job(self) -> Job:
        """Job reading the versions of the active library. It begins the history if there is
        none: this writes in ``.kimport`` only."""
        versions = self.active_library().versions

        def job() -> History:
            kept = versions.all() or versions.start()
            return History(kept, versions.current(), versions.size())

        return job

    def undo_job(self, version: Version, only: Optional[Set[Key]] = None) -> Job:
        """Job preparing to undo a version, or only what it did to some items."""
        imp = self.importer()
        return lambda: restore.undo(imp, version, only)

    def go_back_job(self, version: Version) -> Job:
        """Job preparing the return of the active library to a version."""
        imp = self.importer()
        return lambda: restore.go_back(imp, version)

    def forget_versions_job(self, version: Version) -> Job:
        """Job deleting the versions older than this one, for ever."""
        versions = self.active_library().versions
        return lambda: versions.forget_before(version.number)

    def restored(self, library: str, res: restore.Restoration) -> List[str]:
        """What comes back and what goes away become pending changes, without the Standardize
        step. The last request counts for an item asked several times. Returns the keys of the
        groups of the review it is in."""
        if library not in self.cfg.names():        # deleted meanwhile
            for plan in res.plans:
                plan.cleanup()
            return []
        lib = self.cfg.library(library)
        back = {k: {i.name for p in res.plans for i in getattr(p, k + "s")} for k in review.KINDS}
        gone = {k: set(getattr(res.removed, k + "s")) for k in review.KINDS}
        self.unstage([s for s in self.changes.imports_for(library) if s.plan.from_version
                      and any(i.name in back[k] | gone[k] for k in review.KINDS
                              for i in getattr(s.plan, k + "s"))])
        keys = []
        for plan in res.plans:
            staged = review.StagedImport(library, plan, plan.archive.name)
            self.changes.stage(staged)
            keys.append(staged.key)
        for g in review.build_review(lib, self.entries, review.ChangeSet(), self.content(lib)):
            old = self.changes.marked(library, g.key) or Component()
            marks = Component(*([n for n in getattr(g.component, k + "s") if n in gone[k] or (
                n in getattr(old, k + "s") and n not in back[k])] for k in review.KINDS))
            self.changes.mark(library, g.key, marks)
            if any(n in gone[k] for k in review.KINDS for n in getattr(g.component, k + "s")):
                keys.append(g.key)
        return keys

    # ================================================================ applying
    def apply_job(self) -> Job:
        """Job writing the pending changes of the active library."""
        name = self.active_name()
        imp = self.importer(name)
        staged = list(self.changes.imports_for(name))
        removals = dict(self.changes.removals.get(name, {}))
        return lambda: review.apply_changes(imp, staged, removals)

    def applied(self, report: review.ApplyReport) -> None:
        self.changes.removals.pop(report.library, None)
        self.outside.pop(report.library, None)
        for s in report.applied:
            row = self._row_of(s)
            if row is not None:
                row.analysis = ""
        self.unstage(report.applied)
        self.reload()
        self.keep_archives()

    def close(self) -> None:
        self.keep_archives()
        for r in self.rows:
            r.discard_plan()
        self.changes.discard_all()
