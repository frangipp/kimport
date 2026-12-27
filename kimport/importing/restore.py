"""Components to bring back from the backups of a library.

Before each change, a library copies the files it is about to change into a folder of
``.kimport/backups`` (one per operation). :func:`saved_components` reads these folders and
lists what a change took away or replaced: a :class:`Saved` is a component as it was just
before that change. What the library still holds as it was is left out.

:func:`plan_for` makes an ``ImportPlan`` of it, so it comes back like any import: through the
Review step, with a choice for each item that the library now holds in another version. Only
these items are touched: what was added or changed since then stays.
"""

from __future__ import annotations

import copy
import filecmp
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Tuple

from kimport.importing.importer import Importer
from kimport.importing.plan import FootprintItem, ImportPlan, SymbolItem
from kimport.importing.sources import SourceInfo
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node, QStr, SExprError, parse_file
from kimport.libraries.library import Library, same_item

STAMP = "%Y%m%d-%H%M%S-%f"       # name of a backup folder, see Library
UNREADABLE = (OSError, ValueError, SExprError)

Symbols = Dict[str, Node]


@dataclass(eq=False)
class Saved:
    """A component as it was before a change."""
    name: str
    key: str                                   # stable identifier
    date: str                                  # of the change
    before: str                                # the change, for the user
    contents: str                              # kinds of the items that come back
    replaces: bool = False                     # the library holds another version of an item
    sym_file: Optional[Path] = None            # where the symbols are
    symbols: List[str] = field(default_factory=list)
    footprints: Dict[str, Path] = field(default_factory=dict)
    models: Dict[str, Path] = field(default_factory=dict)     # used by the footprints, or alone


# ===================================================================== backup folders
def _folders(lib: Library) -> Iterator[Tuple[datetime, Library]]:
    """Backups that hold files of this library, each one seen as a library. Several libraries
    may share a root folder, hence its backups."""
    base = lib.meta_dir / "backups"
    if not base.is_dir():
        return
    for folder in base.iterdir():
        try:
            date = datetime.strptime(folder.name, STAMP)
        except ValueError:                     # not made by kimport
            continue
        saved = Library(lib.profile, lib.project_dir)
        saved.root = folder
        if any(p.exists() for p in saved.paths()):
            yield date, saved


def has_backups(lib: Library) -> bool:
    return any(True for _ in _folders(lib))


def _changes(lib: Library) -> Dict[str, str]:
    """What was done after each backup (name of its folder), from the history."""
    out = {}
    for e in lib.history():
        name = re.split(r"[\\/]", e.get("backup") or "")[-1]
        action, what = e.get("action", "import"), e.get("reference") or e.get("archive") or ""
        if action == "remove":
            text = "Removal"
        elif action == "restore":
            text = f"Restoration of {what}"
        else:
            text = f"{'Copy' if action == 'copy' else 'Import'} of {what}"
        out[name] = text
    return out


# ===================================================================== comparisons
def _same_symbol(a: Node, b: Optional[Node]) -> bool:
    """The same, whatever the name the library had: it is in the link to the footprint."""
    if b is None or a == b:                    # quick, and true for most of them
        return b is not None

    def plain(node: Node) -> Node:
        node = copy.deepcopy(node)
        link = ki.get_property(node, "Footprint")
        if link:
            ki.set_property(node, "Footprint", link.rpartition(":")[2])
        return node

    return same_item(plain(a), plain(b))


def _same_footprint(a: Path, b: Optional[Path]) -> bool:
    """The same, wherever the 3D model is."""
    if b is None or not b.is_file():
        return False
    if filecmp.cmp(a, b, shallow=False):
        return True

    def plain(path: Path) -> Node:
        node = parse_file(path)
        for m in ki.footprint_models(node):
            m[1] = QStr(ki.model_basename(m))
        return node

    try:
        return same_item(plain(a), plain(b))
    except UNREADABLE:
        return False


def _same_model(a: Path, b: Optional[Path]) -> bool:
    return b is not None and b.is_file() and filecmp.cmp(a, b, shallow=False)


def _symbols(lib: Library) -> Symbols:
    return {ki.symbol_name(s): s for s in ki.top_symbols(lib.load_symbols())}


def _files(folder: Path, pattern: str) -> Dict[str, Path]:
    return {p.name: p for p in sorted(folder.glob(pattern)) if p.is_file()} if folder.is_dir() else {}


# ===================================================================== the list
def saved_components(lib: Library) -> List[Saved]:
    """What can be brought back, latest change first. Each version of an item is listed once:
    under the change that took it away."""
    changes = _changes(lib)
    out: List[Saved] = []
    now = _symbols(lib)
    after = now                                # the symbols left by the change
    footprints: Dict[str, Path] = {}           # name -> as it was when the change was made, if
    models: Dict[str, Path] = {}               # it has changed since
    for date, saved in sorted(_folders(lib), key=lambda x: x[0], reverse=True):
        symbols: Symbols = {}
        if saved.sym_file.is_file():
            try:
                before = _symbols(saved)
            except UNREADABLE:                 # the others can still be used
                before = after
            symbols = {n: s for n, s in before.items()
                       if not _same_symbol(s, after.get(n)) and not _same_symbol(s, now.get(n))}
            after = before

        def lost(files: Dict[str, Path], later: Dict[str, Path], folder: Path,
                 same: Callable[[Path, Optional[Path]], bool]) -> List[str]:
            names = [n for n, p in files.items() if not same(p, folder / n)
                     and (n not in later or not same(p, later[n]))]
            later.update(files)
            return names

        lost_fps = lost(_files(saved.fp_dir, "*.kicad_mod"), footprints, lib.fp_dir,
                        _same_footprint)
        lost_models = lost(_files(saved.model_dir, "*"), models, lib.model_dir, _same_model)
        out += _components(lib, saved, f"{date:%Y-%m-%d %H:%M}",
                           changes.get(saved.root.name, "Another change"),
                           symbols, now, lost_fps, lost_models, footprints, models)
    return out


def _components(lib: Library, saved: Library, date: str, change: str, symbols: Symbols,
                now: Symbols, lost_fps: List[str], lost_models: List[str],
                footprints: Dict[str, Path], models: Dict[str, Path]) -> List[Saved]:
    """The items lost in one change: a symbol goes with its footprint, a footprint with its 3D
    model. ``footprints`` and ``models``: the files as they were at that time."""
    out: List[Saved] = []
    placed = set()

    def add(kind: str, name: str, symbol: Optional[Node], fps: List[str]) -> None:
        c = Saved(name, f"{saved.root.name}/{kind}/{name}", date, change, "")
        kinds = []
        if symbol is not None:
            c.sym_file, c.symbols = saved.sym_file, [name]
            c.replaces = name in now
            kinds.append("symbol")
        for fp in fps:
            path = c.footprints[fp[:-len(".kicad_mod")]] = footprints[fp]
            c.replaces |= (lib.fp_dir / fp).exists()
            placed.add(fp)
            for model in _model_names(path):
                current = lib.model_dir / model
                if model in models:
                    c.models[model] = models[model]
                elif current.is_file():
                    c.models[model] = current
        if kind == "model":
            c.models[name] = models[name]
        if fps:
            kinds.append("footprint")
        if any(not _same_model(p, lib.model_dir / m) for m, p in c.models.items()):
            kinds.append("3D model")
        placed.update(c.models)
        c.contents = ", ".join(kinds)
        out.append(c)

    for name, node in symbols.items():
        nick, _, fp = (ki.get_property(node, "Footprint") or "").rpartition(":")
        fp += ".kicad_mod"
        # A footprint that has gone in a later change comes too: the symbol needs it.
        with_fp = nick in ("", lib.name) and (fp in lost_fps or (
            fp in footprints and not (lib.fp_dir / fp).exists()))
        add("symbol", name, node, [fp] if with_fp else [])
    for fp in lost_fps:
        if fp not in placed:
            add("footprint", fp[:-len(".kicad_mod")], None, [fp])
    for model in lost_models:                  # used by no footprint
        if model not in placed and not (lib.model_dir / model).exists():
            add("model", model, None, [])
    return out


def _model_names(footprint: Path) -> List[str]:
    """3D models of a footprint, without the ones that belong to KiCad."""
    try:
        return [ki.model_basename(m) for m in ki.footprint_models(parse_file(footprint))
                if not re.match(r"\$\{(?!KIPRJMOD\})", str(m[1]))]
    except UNREADABLE:
        return []


# ===================================================================== bringing back
def plan_for(saved: Saved, target: Importer) -> ImportPlan:
    """Plan bringing ``saved`` back into the library of ``target``."""
    lib = target.lib
    plan = ImportPlan(archive=Path(f"backup of {saved.date}"), reference=saved.name,
                      source=SourceInfo(), from_backup=saved.key)
    for name, path in saved.footprints.items():
        node = parse_file(path)
        names = _model_names(path)
        single = len(names) == len(ki.footprint_models(node)) == 1
        plan.footprints.append(FootprintItem(name, node, saved.models.get(names[0])
                                             if single else None))
    linked = {f.model for f in plan.footprints}
    plan.models = [p for m, p in saved.models.items()
                   if p not in linked and not (lib.model_dir / m).exists()]
    if saved.symbols:
        source = parse_file(saved.sym_file)
        plan.symbol_lib_version = ki.lib_version(source)
        extends = {ki.symbol_name(n): ki.symbol_extends(n) for n in ki.top_symbols(source)}
        present, wanted = set(lib.symbol_names()), set()
        for name in saved.symbols:             # with the parents that have gone
            while name in extends and name not in wanted:
                wanted.add(name)
                parent = extends[name]
                if parent in present:
                    break
                name = parent
        for node in ki.top_symbols(source):
            if ki.symbol_name(node) in wanted:
                link = (ki.get_property(node, "Footprint") or "").rpartition(":")[2]
                plan.symbols.append(SymbolItem(ki.symbol_name(node), node,
                                               link if link in saved.footprints else None))
    target.check_conflicts(plan)
    return plan
