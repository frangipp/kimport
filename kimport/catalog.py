"""Component catalogue: pending archives, and components already imported into
the configured libraries (read from their histories).

This is the model behind the window's component list, and the base of the
commands that add a component to a library or remove it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .archive import ArchiveError
from .importer import ImportPlan, ImportResult, Importer
from .library import Component, Library
from .sources import SourceInfo, label_for

PENDING, CONFLICT, IMPORTED, REMOVED, ERROR = "Ready", "Conflict", "Imported", "Removed", "Error"
ANALYZING, IMPORTING = "Analyzing…", "Importing…"   # background tasks
BUSY = (ANALYZING, IMPORTING)
ERROR_MARK = "✗ "  # start of an error line (coloured by the UI)


@dataclass(eq=False)  # one row = one object: compared by identity
class Entry:
    archive: str                         # archive name
    reference: str = ""
    source: SourceInfo = field(default_factory=SourceInfo)
    library: str = ""                    # target library (pending) or library it is stored in
    status: str = PENDING
    date: str = ""
    archive_path: Optional[str] = None
    component: Component = field(default_factory=Component)
    detail: str = ""                     # text shown below the list
    plan: Optional[ImportPlan] = None    # analysis waiting to be imported

    @property
    def imported(self) -> bool:
        return self.status == IMPORTED

    @property
    def busy(self) -> bool:
        return self.status in BUSY

    @property
    def importable(self) -> bool:
        return self.plan is not None and self.status in (PENDING, CONFLICT)

    def row(self) -> List[str]:
        return [self.archive, self.source.display, self.reference, self.library,
                self.status, self.date.replace("T", " ")[:16]]

    def set_plan(self, plan: ImportPlan, library: str) -> None:
        self.plan = plan
        self.reference = plan.reference
        self.source = plan.source
        self.library = library
        conflict = any(x.conflict == "different" for x in plan.symbols + plan.footprints)
        self.status = CONFLICT if conflict else PENDING
        self.detail = plan.summary()

    def mark_imported(self, res: ImportResult) -> None:
        self.status = IMPORTED
        self.library = res.library
        self.component = res.component
        self.detail = res.plan.summary() + "\n\n" + res.summary()
        self.date = _now()

    def discard_plan(self) -> None:
        if self.plan is not None:
            self.plan.cleanup()
            self.plan = None


def _now() -> str:
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")


# ----------------------------------------------------------------- history
# "written" lines: English since 0.3, French before.
_WRITTEN = re.compile(r"^(symbol|symbole|footprint|empreinte) [^:]+:(\S+)|^(?:3D model|modèle 3D) (.+)$")


def _component_from_written(lines: List[str]) -> Component:
    """Items of an import made by version 0.1 (history without ``items``)."""
    comp = Component()
    for line in lines:
        line = re.sub(r" \(.*\)$", "", line)
        m = _WRITTEN.match(line)
        if not m:
            continue
        if m.group(1) in ("symbol", "symbole"):
            comp.symbols.append(m.group(2))
        elif m.group(1) in ("footprint", "empreinte"):
            comp.footprints.append(m.group(2))
        else:
            comp.models.append(m.group(3))
    return comp


_LEGACY_WORDS = (("modèle 3D", "3D model"), ("symbole", "symbol"), ("empreinte", "footprint"),
                 ("déjà présente", "already present"), ("déjà présent", "already present"),
                 ("identique", "identical"), ("existe déjà", "already exists"),
                 ("conservée", "kept"), ("conservé", "kept"))


def _english(line: str) -> str:
    """History lines written in French by versions 0.1 and 0.2."""
    for fr, en in _LEGACY_WORDS:
        line = line.replace(fr, en)
    return line


def history_entries(libraries: Dict[str, Library]) -> List[Entry]:
    """Components imported into the libraries, oldest to newest. A component
    imported several times appears once; its state (imported or removed) is
    read from disk."""
    found: Dict[tuple, Entry] = {}
    for lib in libraries.values():
        present = None
        for e in lib.history():
            action = e.get("action", "import")
            if action not in ("import", "copy", "forget"):
                continue
            comp = (Component.from_dict(e["items"]) if "items" in e
                    else _component_from_written(e.get("written", []) + e.get("skipped", [])))
            if not comp:
                continue
            key = (lib.name, tuple(sorted(comp.symbols)), tuple(sorted(comp.footprints)))
            if action == "forget":  # removed from the list by the user
                found.pop(key, None)
                continue
            src = SourceInfo(source=e.get("source") or "generic",
                             label=e.get("source_label") or label_for(e.get("source") or ""),
                             distributor=e.get("distributor"),
                             confidence=e.get("confidence") or 0.0)
            entry = Entry(archive=e.get("archive") or "", reference=e.get("reference") or "",
                          source=src, library=lib.name, date=e.get("date") or "",
                          archive_path=e.get("archive_path"), component=comp)
            lines = [f"Archive    : {entry.archive}", f"Reference  : {entry.reference}",
                     f"Source     : {src.display}", f"Library    : {lib.name}",
                     f"Date       : {entry.date.replace('T', ' ')}"]
            if e.get("from_library"):
                lines.append(f"Copied from: {e['from_library']}")
            entry.detail = "\n".join(lines + ["  + " + _english(w) for w in e.get("written", [])]
                                     + ["  = " + _english(w) for w in e.get("skipped", [])])
            if present is None:
                present = (set(lib.symbol_names()), set(lib.footprint_names()))
            alive = (any(s in present[0] for s in comp.symbols)
                     or any(f in present[1] for f in comp.footprints))
            entry.status = IMPORTED if alive else REMOVED
            found.pop(key, None)  # keep the latest one, at its place in time
            found[key] = entry
    return sorted(found.values(), key=lambda x: x.date)


# ----------------------------------------------------------------- operations
def add_to_library(entry: Entry, target: Importer, libraries: Dict[str, Library],
                   policy: str) -> ImportResult:
    """Add a row's component to the ``target`` library: copied from its own
    library if it is still there, otherwise imported again from the archive."""
    src = libraries.get(entry.library)
    plan: Optional[ImportPlan] = None
    if entry.plan is not None:
        plan = entry.plan
        target.check_conflicts(plan)
    elif src is not None and entry.imported:
        plan = target.plan_from_library(src, entry.component, entry.reference,
                                        entry.source, entry.archive)
    elif entry.archive_path and Path(entry.archive_path).is_file():
        plan = target.analyze(Path(entry.archive_path))
    if plan is None:
        raise ArchiveError(f"{entry.reference or entry.archive} is no longer available: neither in "
                           f"a library nor in its original archive")
    try:
        return target.apply(plan, policy)
    finally:
        if plan is not entry.plan:
            plan.cleanup()


def forget(entry: Entry, libraries: Dict[str, Library]) -> None:
    """Remove a component from the list: the tool stops tracking it. Its files
    are left alone."""
    entry.discard_plan()
    lib = libraries.get(entry.library)
    if lib is not None and entry.component and entry.plan is None and entry.status in (
            IMPORTED, REMOVED):
        lib.forget(entry.component)


def remove_from_library(entry: Entry, libraries: Dict[str, Library]) -> List[str]:
    lib = libraries.get(entry.library)
    if lib is None:
        raise KeyError(f"unknown library: {entry.library}")
    removed = lib.remove(entry.component)
    entry.status = REMOVED
    entry.detail += "\n\nRemoved from " + lib.name + ":\n" + "\n".join("  - " + r for r in removed)
    return removed


def find(entries: List[Entry], query: str, library: Optional[str] = None) -> Optional[Entry]:
    """Latest component whose reference, archive, symbol or footprint matches."""
    q = query.lower()
    for e in reversed(entries):
        if library and e.library != library:
            continue
        if q in (e.reference.lower(), e.archive.lower(),
                 *(f.lower() for f in e.component.footprints),
                 *(s.lower() for s in e.component.symbols)):
            return e
    return None
