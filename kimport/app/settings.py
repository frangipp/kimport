"""Applying edited settings: what the Libraries step does when "Save" is clicked.

A :class:`SettingsEdit` holds the settings before and after, the original profile of each
library (to detect renames and layout changes) and the libraries to delete. The page fills
it, asks its questions (:meth:`SettingsEdit.errors`, :meth:`SettingsEdit.to_move`), then
calls :meth:`SettingsEdit.apply`, which moves the files, writes the settings, updates
KiCad's tables and the 3D paths.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from typing import Collection, Dict, List, Optional, Tuple

from kimport.app.config import Config
from kimport.files import norm_path
from kimport.kicad.tables import SCOPES
from kimport.libraries import registration
from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile


@dataclass
class SettingsReport:
    lines: List[str] = field(default_factory=list)
    tables_changed: bool = False          # KiCad must reopen the project to see it

    @property
    def text(self) -> str:
        return "\n".join(self.lines) or "No change."


class SettingsEdit:
    def __init__(self, cfg: Config):
        self.old = cfg
        self.cfg = copy.deepcopy(cfg)     # the edited copy
        # Original profile of each library of ``cfg.libraries`` (None: new library).
        self.origins: List[Optional[LibraryProfile]] = [copy.deepcopy(p) for p in cfg.libraries]
        self.deleted: List[Tuple[LibraryProfile, bool]] = []   # profile, files too?

    # ------------------------------------------------------------ editing
    def add(self, profile: LibraryProfile) -> int:
        """Add a new library; returns its position."""
        self.cfg.libraries.append(profile)
        self.origins.append(None)
        return len(self.cfg.libraries) - 1

    def add_found(self, profiles: List[LibraryProfile]) -> int:
        """Add libraries that were there before kimport; returns the position of the first one.
        They take the place of the empty library of the first start."""
        for i in reversed(range(len(self.cfg.libraries))):
            if self.origins[i] is None and not self.cfg.libraries[i].root.strip():
                self.delete(i, files_too=False)
        first = len(self.cfg.libraries)
        for found in profiles:
            taken, p, n = {name.lower() for name in self.cfg.names()}, found, 2
            while p.name.lower() in taken:     # its files keep their names
                p = replace(found, **found.layout(), name=f"{found.name}{n}")
                n += 1
            self.add(p)
        return first

    def original(self, i: int) -> Optional[Library]:
        """The library as it is on disk (None for a new one)."""
        origin = self.origins[i]
        return Library(origin, self.old.project) if origin is not None else None

    def delete(self, i: int, files_too: bool) -> None:
        """Remove a library from the settings. With ``files_too``, ``apply`` also takes it
        out of KiCad and moves its files to the trash."""
        origin = self.origins.pop(i)
        del self.cfg.libraries[i]
        if origin is not None:            # a new library has nothing on disk
            self.deleted.append((origin, files_too))

    def choose_active(self, name: str, fallback: str) -> None:
        """Keep the library that was called ``name`` active, even if it was renamed."""
        now = {(o or p).name: p.name for p, o in zip(self.cfg.libraries, self.origins)}
        self.cfg.active = now.get(name, fallback)

    # ------------------------------------------------------------ checks
    def errors(self) -> List[str]:
        """Why the settings cannot be saved (empty list when they can)."""
        out = []
        for p in self.cfg.libraries:
            out += [f"{p.name}: {x}" for x in p.problems()]
            if p.kicad and p.scope == "project" and not self.cfg.project_dir:
                out.append(f"{p.name}: choose the project folder, or the Global option")
        names = [n.lower() for n in self.cfg.names()]
        if len(set(names)) != len(names):
            out.append("two libraries have the same name")
        return out

    def _changed(self) -> List[Tuple[Library, Library]]:
        """(before, after) of the libraries whose profile changed."""
        return [(Library(origin, self.old.project), Library(p, self.cfg.project))
                for p, origin in zip(self.cfg.libraries, self.origins)
                if origin is not None and origin != p]

    def to_move(self) -> List[str]:
        """Names of the libraries whose existing files are not where the new layout
        expects them."""
        return [new.name for old, new in self._changed()
                if any(a.exists() and norm_path(a) != norm_path(b)
                       for a, b in zip(old.paths(), new.paths()))]

    def to_relink(self) -> Dict[str, int]:
        """Libraries just added that have footprints with a 3D path that leads nowhere, when the
        library has the model: name -> number of footprints."""
        added = [Library(p, self.cfg.project) for p, origin in zip(self.cfg.libraries, self.origins)
                 if origin is None]
        lost = {lib.name: lib.lost_models() for lib in added}
        return {name: n for name, n in lost.items() if n}

    # ------------------------------------------------------------ applying
    def apply(self, move: Collection[str] = (), relink: Collection[str] = ()) -> SettingsReport:
        """Write everything. ``move``: libraries of :meth:`to_move` whose files must follow
        the new layout (the others are left where they are). ``relink``: the ones of
        :meth:`to_relink` to correct. Else, the files of a library just added do not change."""
        rep = SettingsReport()
        changed = self._changed()
        for old, new in changed:          # refuse before anything is written
            if new.name in move:
                old.check_relocate(new)
        remaining = list(self.cfg.all_libraries().values())
        for origin, files_too in self.deleted:
            if not files_too:
                rep.lines.append(f"{origin.name}: removed from settings (files kept)")
                continue
            old = Library(origin, self.old.project)
            for scope in SCOPES:
                _unregister(old, scope)
            gone = old.delete_files(keep=remaining)
            rep.lines.append(f"{origin.name}: deleted ({len(gone)} file(s)/folder(s) moved to "
                             f"{old.display(old.meta_dir / 'trash')}, removed from KiCad)")
            rep.tables_changed = True
        for old, new in changed:
            if new.name in move:
                old.relocate(new, keep=[x for x in remaining if x.name != new.name])
                rep.lines.append(f"{new.name}: files moved to the new layout")
            if old.name != new.name:      # the old entry leaves the tables
                for scope in SCOPES:
                    _unregister(old, scope)
        added = {p.name for p, origin in zip(self.cfg.libraries, self.origins) if origin is None}
        self.cfg.save()
        for lib in self.cfg.all_libraries().values():
            lib.ensure()
            try:
                done = {k: v for k, v in registration.sync_kicad(lib).items()
                        if v not in ("already present", "no")}
            except (OSError, ValueError) as e:
                done = {"KiCad": f"not added ({e})"}
            if done:
                rep.lines.append(f"{lib.name}: " + ", ".join(f"{k} {v}" for k, v in done.items()))
                rep.tables_changed = True
            if lib.name in added and lib.name not in relink:
                continue
            lib.begin()
            n = lib.relink_models()       # the project may be another one
            if n:
                rep.lines.append(f"{lib.name}: {n} 3D path(s) updated")
        return rep


def _unregister(lib: Library, scope: str) -> None:
    try:
        registration.unregister(lib, scope, any_maker=True)
    except (OSError, ValueError):         # no table there: nothing to remove
        pass
