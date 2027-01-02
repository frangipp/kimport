"""Pending changes of a library, and the tree that reviews them before they are
written.

Nothing is written to a library when a component is chosen for import or for
removal: the change is *staged* in a :class:`ChangeSet`. :func:`build_review`
then describes the whole library as it will be once the changes are applied:
one :class:`Group` per component (symbol, footprint, 3D model), each part with
the change that awaits it. :func:`apply_changes` writes everything at once.

A component imported into a library whose item already exists, with a
different content, is a *conflict*: the user chooses, item by item, to replace
the existing one, keep both (rename) or keep the existing one. Changes cannot
be applied while a conflict has no choice.
"""

from __future__ import annotations

import filecmp
import itertools
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from kimport.importing import pinout
from kimport.importing.catalog import IMPORTED, Entry
from kimport.importing.importer import Importer, free_item_name
from kimport.importing.plan import ImportPlan, ImportResult
from kimport.kicad import items as ki
from kimport.kicad.geometry import Pad, pads
from kimport.kicad.sexpr import SExprError, parse_file
from kimport.libraries.backups import short_list
from kimport.libraries.library import Component, Library
from kimport.libraries.versions import Version

# What happens to a part.
UNCHANGED = "unchanged"
ADD = "add"              # new in the library
REPLACE = "replace"      # overwrites the existing item (conflict, choice "replace")
RENAME = "rename"        # added under a free name (conflict, choice "keep both")
KEEP = "keep"            # not written: the existing item stays (conflict, choice "keep existing")
IDENTICAL = "identical"  # already in the library, identical: nothing to write
CONFLICT = "conflict"    # differs from the existing item: a choice is needed
REMOVE = "remove"        # removed from the library
REPLACED = "replaced"    # existing item that a staged import will overwrite
IN_USE = "in use"        # marked for removal but kept: another part still needs it

MISSING = "missing"      # imported, then removed outside kimport

CHANGES = (ADD, REPLACE, RENAME, CONFLICT, REMOVE, REPLACED)  # something will be written
KINDS = ("symbol", "footprint", "model")

# Where a component comes from.
KIMPORT = "kimport"   # imported with kimport (it is in the history)
MANUAL = "manual"     # in the library, added some other way
STAGED = "staged"     # import waiting to be applied

_ids = itertools.count(1)


@dataclass(eq=False)
class StagedImport:
    """An import waiting in the change set. It owns its plan (and the plan's
    temporary folder)."""
    library: str
    plan: ImportPlan
    archive: str = ""
    id: int = field(default_factory=lambda: next(_ids))

    @property
    def reference(self) -> str:
        return self.plan.reference

    @property
    def key(self) -> str:
        return f"staged:{self.id}"

    def discard(self) -> None:
        self.plan.cleanup()


@dataclass(eq=False)
class Part:
    kind: str                 # symbol | footprint | model
    name: str
    change: str = UNCHANGED
    note: str = ""            # shown next to the change ("as X_1", "used by Y"...)
    item: object = None       # SymbolItem/FootprintItem of a staged import (its conflict)


@dataclass(eq=False)
class Group:
    """One component of the tree."""
    key: str                  # stable identifier (removal marks are kept under it)
    title: str
    origin: str               # KIMPORT | MANUAL | STAGED
    parts: List[Part] = field(default_factory=list)
    subtitle: str = ""        # archive and source
    entry: Optional[Entry] = None
    staged: Optional[StagedImport] = None
    unlinked: List[str] = field(default_factory=list)     # symbols whose footprint is to choose
    pin_errors: List[str] = field(default_factory=list)   # pins without a pad, pads without a pin

    @property
    def conflicts(self) -> List[Part]:
        """The parts that wait for a choice. A 3D model follows its footprint."""
        return [p for p in self.parts if p.change == CONFLICT and p.item is not None]

    @property
    def changed(self) -> bool:
        return self.origin == STAGED or any(p.change in CHANGES for p in self.parts)

    @property
    def component(self) -> Component:
        """What the library holds of it."""
        comp = Component()
        for p in self.parts:
            if p.change != MISSING:
                getattr(comp, p.kind + "s").append(p.name)
        return comp

    @property
    def change(self) -> str:
        """Summary state of the component, for its row in the tree."""
        changes = {p.change for p in self.parts}
        if self.origin == STAGED:
            if CONFLICT in changes:
                return CONFLICT
            return ADD if changes & {ADD, REPLACE, RENAME} else IDENTICAL
        if REMOVE in changes:
            return REMOVE
        if REPLACED in changes:
            return REPLACED
        return MISSING if MISSING in changes else UNCHANGED


class ChangeSet:
    """Changes waiting to be applied, for every library."""

    def __init__(self):
        self.imports: List[StagedImport] = []
        # library name -> group key -> items marked for removal
        self.removals: Dict[str, Dict[str, Component]] = {}

    # ------------------------------------------------------------ imports
    def stage(self, staged: StagedImport) -> None:
        self.imports.append(staged)

    def unstage(self, staged: StagedImport) -> None:
        self.imports = [s for s in self.imports if s is not staged]
        staged.discard()

    def imports_for(self, library: str) -> List[StagedImport]:
        return [s for s in self.imports if s.library == library]

    def is_staged(self, library: str, archive: str, reference: str) -> bool:
        return any(s.library == library and s.archive == archive and s.reference == reference
                   for s in self.imports)

    # ------------------------------------------------------------ removals
    def mark(self, library: str, key: str, comp: Component) -> None:
        if comp:
            self.removals.setdefault(library, {})[key] = comp
        else:
            self.unmark(library, key)

    def unmark(self, library: str, key: str) -> None:
        self.removals.get(library, {}).pop(key, None)

    def marked(self, library: str, key: str) -> Optional[Component]:
        return self.removals.get(library, {}).get(key)

    # ------------------------------------------------------------ state
    def count(self, library: Optional[str] = None) -> int:
        """Staged imports and components marked for removal."""
        libs = [library] if library else {s.library for s in self.imports} | set(self.removals)
        return sum(len(self.imports_for(n)) + len(self.removals.get(n, {})) for n in libs)

    def libraries(self) -> List[str]:
        return sorted(n for n in {s.library for s in self.imports} | set(self.removals)
                      if self.count(n))

    def clear(self, library: str, discard: bool = True) -> None:
        for s in self.imports_for(library):
            if discard:
                s.discard()
        self.imports = [s for s in self.imports if s.library != library]
        self.removals.pop(library, None)

    def discard_all(self) -> None:
        for s in self.imports:
            s.discard()
        self.imports, self.removals = [], {}


# ===================================================================== the tree
@dataclass
class Lost:
    """What was removed from a library outside kimport, known from its versions."""
    symbols: Dict[str, List[str]] = field(default_factory=dict)       # symbol -> its footprint
    footprints: Dict[str, List[str]] = field(default_factory=dict)    # footprint -> 3D file names
    models: Dict[str, List[str]] = field(default_factory=dict)
    recent: Set[Tuple[str, str]] = field(default_factory=set)         # since the last "Apply"

    @classmethod
    def read(cls, lib: Library) -> "Lost":
        out = cls()
        for (kind, name), (content, recent) in lib.versions.removed_outside().items():
            links: List[str] = []
            try:
                if kind == "symbol":
                    link = ki.get_property(lib.versions.node(kind, content), "Footprint") or ""
                    nick, _, fp = link.rpartition(":")
                    links = [fp] if fp and nick in ("", lib.name) else []
                elif kind == "footprint":
                    links = [ki.model_basename(m) for m in ki.footprint_models(
                        lib.versions.node(kind, content))]
            except (OSError, ValueError):          # damaged: only its name is known
                pass
            getattr(out, kind + "s")[name] = links
            if recent:
                out.recent.add((kind, name))
        return out


@dataclass
class LibraryContent:
    """What a library holds on disk."""
    symbols: Dict[str, Optional[str]] = field(default_factory=dict)   # symbol -> linked footprint
    footprints: Dict[str, List[str]] = field(default_factory=dict)    # footprint -> 3D file names
    models: List[str] = field(default_factory=list)
    extends: Dict[str, Optional[str]] = field(default_factory=dict)   # symbol -> parent symbol
    lost: "Lost" = field(default_factory=lambda: Lost())              # see ``Lost.read``
    pins: Dict[str, pinout.Contacts] = field(default_factory=dict)    # symbol -> its pins
    pads: Dict[str, List[Pad]] = field(default_factory=dict)          # footprint -> its pads

    @classmethod
    def read(cls, lib: Library) -> "LibraryContent":
        out = cls()
        if lib.sym_file.exists():
            symbols = ki.top_symbols(lib.load_symbols())
            out.pins = pinout.pins_by_number(symbols)
            for s in symbols:
                link = ki.get_property(s, "Footprint") or ""
                nick, _, fp = link.rpartition(":")
                out.symbols[ki.symbol_name(s)] = fp if fp and nick in ("", lib.name) else None
                out.extends[ki.symbol_name(s)] = ki.symbol_extends(s)
        if lib.fp_dir.is_dir():
            for p in sorted(lib.fp_dir.glob("*.kicad_mod")):
                try:
                    node = parse_file(p)
                    models = [ki.model_basename(m) for m in ki.footprint_models(node)]
                    out.pads[p.stem] = pads(node)
                except (OSError, ValueError, SExprError, UnicodeDecodeError):
                    models = []
                out.footprints[p.stem] = models
        if lib.model_dir.is_dir():
            out.models = sorted(p.name for p in lib.model_dir.iterdir()
                                if p.is_file() and not p.name.endswith(".kimport-tmp"))
        return out

    def models_of(self, footprint: str) -> List[str]:
        names = {m.lower(): m for m in self.models}
        return [names[m.lower()] for m in self.footprints.get(footprint, []) if m.lower() in names]


def build_review(lib: Library, entries: Iterable[Entry], changes: ChangeSet,
                 content: Optional[LibraryContent] = None) -> List[Group]:
    """The library as it will be once the changes are applied: staged imports
    first, then every component already in the library (imported with kimport
    or added by hand)."""
    content = content or LibraryContent.read(lib)
    groups = _existing_groups(lib, entries, content)
    removed_fps, removed_syms = set(), set()
    for g in groups:
        marked = changes.marked(lib.name, g.key)
        if marked:
            removed_fps.update(marked.footprints)
            removed_syms.update(marked.symbols)
    parents = ki.needed_parents(content.extends, removed_syms)
    uses = dict(content.footprints)            # footprint -> its 3D models, once applied
    for s in changes.imports_for(lib.name):
        for f in s.plan.footprints:
            if f.name in uses and f.resolution == "replace":
                uses[f.name] = ([f.model_name] if f.model else
                                [ki.model_basename(m) for m in ki.footprint_models(f.node)])
    for g in groups:
        marked = changes.marked(lib.name, g.key)
        if not marked:
            continue
        for p in g.parts:
            if p.name not in getattr(marked, p.kind + "s"):
                continue
            p.change = REMOVE
            if p.kind == "symbol" and p.name in parents:
                p.change, p.note = IN_USE, "kept: parent of " + ", ".join(parents[p.name])
            elif p.kind == "model":
                users = [fp for fp, models in uses.items()
                         if fp not in removed_fps and p.name.lower() in map(str.lower, models)]
                if users:
                    p.change, p.note = IN_USE, "kept: used by " + ", ".join(users)
    staged = [_staged_group(lib, s, content) for s in changes.imports_for(lib.name)]
    replaced = {(p.kind, p.name): g.title for g in staged for p in g.parts if p.change == REPLACE}
    for g in groups:
        for p in g.parts:
            if p.change == UNCHANGED and (p.kind, p.name) in replaced:
                p.change, p.note = REPLACED, "replaced by " + replaced[(p.kind, p.name)]
    groups.sort(key=lambda g: g.title.lower())
    return staged + groups


def _existing_groups(lib: Library, entries: Iterable[Entry],
                     content: LibraryContent) -> List[Group]:
    entries = list(entries)
    used = {k: set() for k in KINDS}
    groups: List[Group] = []
    models = {m.lower(): m for m in content.models}

    def take(kind: str, names: Iterable[str]) -> List[Part]:
        parts = []
        for n in names:
            if n in used[kind]:
                continue
            used[kind].add(n)
            parts.append(Part(kind, n))
        return parts

    for e in sorted(entries, key=lambda x: x.date, reverse=True):  # the latest import wins
        if e.library != lib.name or e.status != IMPORTED:
            continue
        comp = e.component
        linked = {content.symbols.get(s) for s in comp.symbols}
        footprints = sorted(comp.footprints, key=lambda f: f not in linked)   # shown first
        parts = (take("symbol", [s for s in comp.symbols if s in content.symbols])
                 + take("footprint", [f for f in footprints if f in content.footprints])
                 + take("model", [models[m.lower()] for m in comp.models if m.lower() in models]))
        if parts:
            parts += _missing(e, content, used, models)
            key = "kimport:" + "|".join(sorted(comp.symbols) + sorted(comp.footprints))
            src = e.source.display if e.source.source != "generic" else ""
            title = e.reference or e.archive or parts[0].name
            symbols = [p.name for p in parts if p.kind == "symbol"]
            if symbols and title not in symbols:   # renamed ("keep both") or another name
                title += f" ({symbols[0]})"
            groups.append(Group(key, title, KIMPORT, parts,
                                subtitle=" · ".join(x for x in (e.archive, src) if x), entry=e))

    lost = content.lost

    def gone(kind: str, name: str) -> List[Part]:
        if name in used[kind]:
            return []
        used[kind].add(name)
        return [Part(kind, name, MISSING)]

    def with_models(fp: str) -> List[Part]:
        """A footprint and its 3D models, there or not."""
        if fp in used["footprint"]:
            return []
        if fp in content.footprints:
            parts, names = take("footprint", [fp]), content.footprints[fp]
        elif fp in lost.footprints:
            parts, names = gone("footprint", fp), lost.footprints[fp]
        else:
            return []
        for m in names:
            if m.lower() in models:
                parts += take("model", [models[m.lower()]])
            elif m in lost.models:
                parts += gone("model", m)
        return parts

    users: Dict[str, List[str]] = {}               # footprint -> symbols removed recently
    for sym, links in lost.symbols.items():
        if ("symbol", sym) in lost.recent:
            for fp in links:
                users.setdefault(fp, []).append(sym)

    for sym, fp in content.symbols.items():   # added by hand: symbol, its footprint, its 3D
        if sym not in used["symbol"]:
            groups.append(Group("manual:symbol:" + sym, sym, MANUAL,
                                take("symbol", [sym]) + (with_models(fp) if fp else [])))
    for fp in content.footprints:
        if fp not in used["footprint"]:
            parts = [p for sym in users.get(fp, []) for p in gone("symbol", sym)]
            groups.append(Group("manual:footprint:" + fp, fp, MANUAL, parts + with_models(fp)))
    # Nothing left of it: told until the next "Apply".
    imported = {(kind, n) for e in entries if e.library == lib.name
                for kind in KINDS for n in getattr(e.component, kind + "s")}

    def add_lost(kind: str, name: str, parts: List[Part]) -> None:
        groups.append(Group(f"lost:{kind}:{name}", name,
                            KIMPORT if (kind, name) in imported else MANUAL, parts))

    for sym, links in lost.symbols.items():
        if ("symbol", sym) in lost.recent and sym not in used["symbol"]:
            parts = gone("symbol", sym) + [p for fp in links for p in with_models(fp)]
            add_lost("symbol", sym, parts)
    for fp in lost.footprints:
        if ("footprint", fp) in lost.recent and fp not in used["footprint"]:
            add_lost("footprint", fp, with_models(fp))
    for m in content.models:
        if m not in used["model"]:
            groups.append(Group("manual:model:" + m, m, MANUAL, take("model", [m]),
                                subtitle="3D model used by no footprint"))
    return groups


def _missing(entry: Entry, content: LibraryContent, used: Dict[str, set],
             models: Dict[str, str]) -> List[Part]:
    """What a component has lost without kimport: a file deleted, or an item renamed."""
    there = {"symbol": content.symbols, "footprint": content.footprints, "model": models}
    parts = []
    for kind in KINDS:
        for n in getattr(entry.component, kind + "s"):
            if ((n.lower() if kind == "model" else n) in there[kind] or n in used[kind]
                    or n in getattr(entry.removed, kind + "s")):
                continue
            used[kind].add(n)                  # told once, for the latest import
            parts.append(Part(kind, n, MISSING))
    return parts


def _conflict_change(item, taken: set) -> Tuple[str, str]:
    if item.conflict == "identical":
        return IDENTICAL, "already in the library"
    if item.conflict != "different":
        return ADD, ""
    if item.resolution is None:
        return CONFLICT, "differs from the one in the library"
    if item.resolution == "replace":
        return REPLACE, "replaces the existing one"
    if item.resolution == "rename":
        return RENAME, "added as " + free_item_name(item.name, taken)
    return KEEP, "the existing one is kept"


def _staged_group(lib: Library, staged: StagedImport, content: LibraryContent) -> Group:
    plan = staged.plan
    src = plan.source.display if plan.source.source != "generic" else ""
    origin = f"copied from {plan.from_library}" if plan.from_library else staged.archive
    g = Group(staged.key, plan.reference or staged.archive, STAGED,
              subtitle=" · ".join(x for x in (origin, src) if x), staged=staged)
    g.unlinked, g.pin_errors = pinout.unlinked(plan), pinout.errors(plan, content)
    models = {m.lower(): m for m in content.models}
    for s in plan.symbols:
        change, note = _conflict_change(s, set(content.symbols))
        g.parts.append(Part("symbol", s.name, change, note, item=s))
    linked = plan.linked()
    footprints = [f for f in plan.footprints if not f.left_out]
    several = len(footprints) > 1
    files: List[Part] = []
    for f in linked + [f for f in footprints if all(f is not x for x in linked)]:
        change, note = _conflict_change(f, set(content.footprints))
        g.parts.append(Part("footprint", f.name, change, note or _users(plan, f, several), item=f))
        if f.model is not None:
            files.append(_model_part(lib, f, change, models, content))
    g.parts += _once(files)
    for m in plan.models:
        change, note = _conflict_change(m, set())
        if change == RENAME:
            note = "added as " + _free_file(m.name, set(content.models))
        g.parts.append(Part("model", m.name, change, note, item=m))
    return g


def _users(plan: ImportPlan, footprint, several: bool) -> str:
    """Which symbols use a footprint, when the import has several."""
    names = [s.name for s in plan.symbols if plan.footprint_of(s) is footprint] if several else []
    return "used by " + ", ".join(names) if names else ""


def _model_part(lib: Library, f, change: str, models: Dict[str, str],
                content: LibraryContent) -> Part:
    """What happens to the 3D file of a footprint."""
    name = f.model_name
    if change == KEEP:                 # nothing is written
        return Part("model", name, KEEP)
    if change == CONFLICT:             # nothing is decided yet
        return Part("model", name, CONFLICT, "follows its footprint")
    if name.lower() not in models:
        return Part("model", name, ADD)
    if _same_file(f.model, lib.model_dir / models[name.lower()]):
        return Part("model", name, IDENTICAL, "already in the library")
    if change == REPLACE:
        return Part("model", name, REPLACE, "replaces the existing one")
    return Part("model", name, RENAME, "a different file has this name: added as " + _free_file(
        name, set(content.models)))


def _once(files: List[Part]) -> List[Part]:
    """One part for a 3D file that several footprints share: it is written once. What a footprint
    writes counts more than what another one does not write."""
    written = {p.name for p in files if p.change not in (KEEP, CONFLICT)}
    out: Dict[Tuple[str, str], Part] = {}
    for p in files:
        if p.change not in (KEEP, CONFLICT) or p.name not in written:
            out.setdefault((p.name, p.change), p)
    return list(out.values())


def _same_file(a, b) -> bool:
    try:
        return filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


def _free_file(name: str, taken: set) -> str:
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    i = 1
    while f"{stem}_{i}{dot}{ext}" in taken:
        i += 1
    return f"{stem}_{i}{dot}{ext}"


# ===================================================================== filters, totals
FILTERS = ("all", "changes", "conflicts", "kimport", "manual")
FILTER_LABELS = {
    "all": "All components",
    "changes": "Pending changes",
    "conflicts": "Conflicts",
    "kimport": "Imported with kimport",
    "manual": "Added outside kimport",
}


def filter_groups(groups: List[Group], text: str = "", mode: str = "all") -> List[Group]:
    q = text.strip().lower()
    out = []
    for g in groups:
        if mode == "changes" and not g.changed:
            continue
        if mode == "conflicts" and not g.conflicts:
            continue
        if mode == "kimport" and g.origin != KIMPORT:
            continue
        if mode == "manual" and g.origin != MANUAL:
            continue
        if q and q not in g.title.lower() and q not in g.subtitle.lower() and not any(
                q in p.name.lower() for p in g.parts):
            continue
        out.append(g)
    return out


def totals(groups: List[Group]) -> Counter:
    """Number of parts by (change, kind)."""
    return Counter((p.change, p.kind) for g in groups for p in g.parts)


def unlinked(groups: List[Group]) -> int:
    """Imports with a footprint to choose."""
    return sum(bool(g.unlinked) for g in groups)


def pin_errors(groups: List[Group]) -> int:
    """Imports whose pins and pads do not match."""
    return sum(bool(g.pin_errors) for g in groups)


def unresolved(groups: List[Group]) -> int:
    return sum(len(g.conflicts) for g in groups if g.origin == STAGED)


# ===================================================================== applying
@dataclass
class ApplyReport:
    library: str
    removed: List[str] = field(default_factory=list)
    results: List[ImportResult] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    applied: List[StagedImport] = field(default_factory=list)
    version: Optional[Version] = None              # the one these changes made
    outside: Optional[Version] = None              # what had changed outside kimport before
    problem: str = ""                              # why the version could not be kept

    def text(self) -> str:
        lines = []
        if self.removed:
            lines.append(f"Removed from {self.library}:")
            lines += [f"  - {r}" for r in self.removed]
        for r in self.results:
            lines.append(r.summary())
        lines += self.errors
        if self.outside:
            lines.append(f"Version {self.outside.number}: changes made outside kimport, kept first")
        if self.version:
            lines.append(f"Version {self.version.number} of {self.library} is in the history")
        if self.problem:
            lines.append(f"! This version could not be kept in the history: {self.problem}")
        return "\n".join(lines) or "Nothing to apply."


def apply_changes(importer: Importer, staged: List[StagedImport],
                  removals: Dict[str, Component]) -> ApplyReport:
    """Write the staged changes of the library of ``importer``: removals first, then imports.
    They make one version of the library. Raises ``ValueError`` if a conflict has no choice."""
    lib = importer.lib
    waiting = [s.reference for s in staged if s.plan.unresolved()]
    if waiting:
        raise ValueError("conflicts to resolve first: " + ", ".join(waiting))
    report = ApplyReport(lib.name)
    comp = Component()
    for c in removals.values():
        for kind in KINDS:
            getattr(comp, kind + "s").extend(
                x for x in getattr(c, kind + "s") if x not in getattr(comp, kind + "s"))
    with lib.change("") as change:
        if comp:
            report.removed = lib.remove(comp)
        for s in staged:
            try:
                importer.check_conflicts(s.plan)   # the library changed: removals above
                if s.plan.unresolved():
                    raise ValueError("new conflict with the library, review it again")
                report.results.append(importer.apply(s.plan))
                report.applied.append(s)
            except Exception as e:  # noqa: BLE001 - reported, the others go on
                report.errors.append(f"✗ {s.reference}: {e}")
        left = lib.present(Component(models=[m for m in comp.models if not any(
            r.endswith(f" {m}") for r in report.removed)]))
        if left:                                   # used by a footprint that was replaced since
            report.removed += lib.remove(left)
        change.text = _version_text(report, comp)
    report.version, report.outside, report.problem = (change.version, change.outside,
                                                      change.problem)
    return report


def _version_text(report: ApplyReport, removed: Component) -> str:
    """What was applied, in one line."""
    groups: Dict[str, List[str]] = {}
    for s in report.applied:
        plan = s.plan
        what = (f"Back from {plan.from_version}:" if plan.from_version
                else "Copy of" if plan.from_library else "Import of")
        groups.setdefault(what, []).append(plan.reference or s.archive)
    names = removed.symbols or removed.footprints or removed.models
    if report.removed and names:
        groups["Removal of"] = names
    text = "; ".join(f"{what} {short_list(names)}" for what, names in groups.items())
    return text[:1].upper() + text[1:] or "Unfinished change"
