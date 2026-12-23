"""Archive import in two steps: analyse (plan), then apply.

The analysis changes nothing: it extracts the archive into a temporary folder,
detects where it comes from, converts old formats if needed, links symbols,
footprints and 3D models, and lists the conflicts with the library. Applying the
plan then writes to the library, following the choice made for each conflict.

A plan can also be built from a component already stored in another library
(:meth:`Importer.plan_from_library`), so copying a component between libraries
reuses the whole import path.
"""

from __future__ import annotations

import copy
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from kimport.files import file_sha256
from kimport.importing.archive import ArchiveError, Inventory, extract_zip, inventory
from kimport.importing.sources import SourceInfo, detect, guess_reference
from kimport.kicad import items as ki
from kimport.kicad.kicadcli import KicadCli, KicadCliError
from kimport.kicad.sexpr import Node, SExprError, parse_file
from kimport.libraries.library import Component, Library, same_item

POLICIES = ("replace", "rename", "skip")


@dataclass
class SymbolItem:
    name: str
    node: Node
    footprint: Optional[str] = None       # name of the linked imported footprint
    conflict: Optional[str] = None        # None | "identical" | "different"
    resolution: Optional[str] = None      # what to do if "different": one of POLICIES


@dataclass
class FootprintItem:
    name: str
    node: Node
    model: Optional[Path] = None          # linked source 3D file
    conflict: Optional[str] = None
    resolution: Optional[str] = None


@dataclass
class ImportPlan:
    archive: Path                         # original archive (may no longer exist)
    reference: str
    source: SourceInfo
    symbols: List[SymbolItem] = field(default_factory=list)
    footprints: List[FootprintItem] = field(default_factory=list)
    symbol_lib_version: str = ki.DEFAULT_SYMBOL_LIB_VERSION
    warnings: List[str] = field(default_factory=list)
    converted: bool = False
    sha256: Optional[str] = None
    from_library: Optional[str] = None    # copied from this library
    standard: Any = None                  # standardize.State, once standardized
    _tmp: Optional[tempfile.TemporaryDirectory] = None

    @property
    def items(self) -> list:
        return [*self.symbols, *self.footprints]

    def unresolved(self) -> list:
        """Items in conflict with the library for which no choice was made."""
        return [x for x in self.items if x.conflict == "different" and x.resolution is None]

    def resolve(self, policy: str) -> None:
        """Make the same choice for every item that has none yet."""
        if policy not in POLICIES:
            raise ValueError(f"unknown policy: {policy}")
        for item in self.items:
            if item.resolution is None:
                item.resolution = policy

    def cleanup(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None

    def summary(self) -> str:
        lines = [f"Archive    : {self.archive.name}",
                 f"Reference  : {self.reference}",
                 f"Source     : {self.source.display} (confidence {self.source.confidence:.0%})"]
        if self.from_library:
            lines.append(f"Copied from library {self.from_library}")
        for s in self.symbols:
            c = f"  [{s.conflict}]" if s.conflict else ""
            lines.append(f"  Symbol    {s.name} -> footprint {s.footprint or '(none)'}{c}")
        for f in self.footprints:
            c = f"  [{f.conflict}]" if f.conflict else ""
            lines.append(f"  Footprint {f.name} -> 3D {f.model.name if f.model else '(none)'}{c}")
        for w in self.warnings:
            lines.append(f"  ! {w}")
        return "\n".join(lines)


@dataclass
class ImportResult:
    plan: ImportPlan
    written: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    backup_dir: Optional[Path] = None
    backup_text: str = ""                 # displayed path (relative to the project)
    library: str = ""
    component: Component = field(default_factory=Component)  # items present after the import

    def summary(self) -> str:
        lines = [f"{self.plan.reference} imported into {self.library}."]
        lines += [f"  + {w}" for w in self.written]
        lines += [f"  = {s}" for s in self.skipped]
        if self.backup_dir:
            lines.append(f"  Backup: {self.backup_text or self.backup_dir}")
        return "\n".join(lines)


class Importer:
    def __init__(self, library: Library, cli: Optional[KicadCli] = None):
        self.lib = library
        self.cli = cli or KicadCli(None)

    # ================================================================ analysis
    def analyze(self, archive: Path) -> ImportPlan:
        archive = Path(archive)
        tmp = tempfile.TemporaryDirectory(prefix="kimport_")
        try:
            work = Path(tmp.name)
            src_dir = work / "src"
            src_dir.mkdir()
            if archive.is_dir():
                shutil.copytree(archive, src_dir, dirs_exist_ok=True)
            else:
                extract_zip(archive, src_dir)
            inv = inventory(src_dir)
            if not inv.has_cad:
                raise ArchiveError("no KiCad symbol or footprint in the archive")
            plan = ImportPlan(archive=archive, reference=guess_reference(archive.name),
                              source=detect(archive.name, inv), _tmp=tmp,
                              sha256=file_sha256(archive) if archive.is_file() else None)
            self._load_symbols(plan, inv, work)
            self._load_footprints(plan, inv, work)
            self._link_models(plan, inv)
            self._link_symbols(plan)
            if not plan.symbols and not plan.footprints:
                raise ArchiveError("nothing to import: " + ("; ".join(plan.warnings)
                                                            or "unreadable KiCad files"))
            self.check_conflicts(plan)
            return plan
        except Exception:
            tmp.cleanup()
            raise

    def _load_symbols(self, plan: ImportPlan, inv: Inventory, work: Path) -> None:
        files = inv.of("symbol")
        if not files and inv.of("legacy_symbol"):
            if not self.cli.available:
                plan.warnings.append("legacy symbol (.lib): kicad-cli is needed "
                                     "to convert it, symbol skipped")
                return
            files = []
            for i, f in enumerate(inv.of("legacy_symbol")):
                try:
                    files.append(self.cli.upgrade_symbol_lib(f, work / "conv" / f"sym{i}.kicad_sym"))
                    plan.converted = True
                except KicadCliError as e:
                    plan.warnings.append(f"cannot convert {f.name}: {e}")
        seen: Dict[str, Node] = {}
        version = "0"
        for f in files:
            if self.cli.available:
                try:
                    f = self.cli.upgrade_symbol_lib(f, work / "conv" / ("up_" + f.name))
                    plan.converted = True
                except KicadCliError as e:
                    plan.warnings.append(f"cannot upgrade {f.name}: {e}")
            try:
                lib = parse_file(f)
                syms = ki.top_symbols(lib)
            except (SExprError, ValueError, UnicodeDecodeError) as e:
                plan.warnings.append(f"{f.name} is unreadable: {e}")
                continue
            version = max(version, ki.lib_version(lib))
            for s in syms:
                name = ki.symbol_name(s)
                if name in seen:  # same symbol present in several folders (v6, v7...)
                    continue
                seen[name] = s
        plan.symbol_lib_version = version if version != "0" else ki.DEFAULT_SYMBOL_LIB_VERSION
        # Own names + update of the derived symbols (extends).
        renames = {}
        for old, node in seen.items():
            new = ki.sanitize_name(old)
            if new != old:
                ki.rename_symbol(node, new)
                renames[old] = new
        for node in seen.values():
            parent = ki.symbol_extends(node)
            if parent in renames:
                ki.set_extends(node, renames[parent])
        plan.symbols = [SymbolItem(ki.symbol_name(n), n) for n in seen.values()]

    def _load_footprints(self, plan: ImportPlan, inv: Inventory, work: Path) -> None:
        files = inv.of("footprint")
        legacy = inv.of("legacy_footprint")
        if not files and legacy:
            if not self.cli.available:
                plan.warnings.append("legacy footprint (.mod): kicad-cli is needed "
                                     "to convert it, footprint skipped")
                return
            files = legacy
        if files and self.cli.available:
            try:
                files = self.cli.upgrade_footprints(files, work / "conv" / "fp.pretty")
                plan.converted = True
            except KicadCliError as e:
                plan.warnings.append(f"cannot upgrade footprints: {e}")
                files = [f for f in files if f.suffix.lower() == ".kicad_mod"]
        seen: Dict[str, FootprintItem] = {}
        for f in files:
            try:
                node = parse_file(f)
                name = ki.footprint_name(node)
            except (SExprError, ValueError, UnicodeDecodeError) as e:
                plan.warnings.append(f"{f.name} is unreadable: {e}")
                continue
            # The reference name is the file name (the one KiCad uses).
            name = ki.sanitize_name(f.stem if f.stem else name)
            if name in seen:
                continue
            ki.rename_footprint(node, name)
            seen[name] = FootprintItem(name, node)
        plan.footprints = list(seen.values())

    def _link_models(self, plan: ImportPlan, inv: Inventory) -> None:
        steps = inv.of("model")
        wrls = inv.of("model_wrl")
        if not steps and wrls:
            plan.warnings.append("only a VRML model (.wrl) is provided: it is not imported "
                                 "(STEP models are preferred)")
        if not steps:
            return
        by_stem = {}
        for m in steps:
            by_stem.setdefault(m.stem.lower(), m)
        used = set()
        for fp in plan.footprints:
            choice = None
            for model in ki.footprint_models(fp.node):  # 1) path already given in the footprint
                stem = Path(ki.model_basename(model)).stem.lower()
                if stem in by_stem:
                    choice = by_stem[stem]
                    break
            if choice is None:                          # 2) same name as the footprint
                choice = by_stem.get(fp.name.lower())
            fp.model = choice
            if choice:
                used.add(choice)
        orphans = [m for m in steps if m not in used]
        lonely = [fp for fp in plan.footprints if fp.model is None]
        if len(lonely) == 1 and len(orphans) == 1:       # 3) only one of each
            lonely[0].model = orphans[0]
            orphans = []
        for m in orphans:
            plan.warnings.append(f"3D model {m.name} is not linked to a footprint")

    def _link_symbols(self, plan: ImportPlan) -> None:
        fp_names = {f.name.lower(): f.name for f in plan.footprints}
        for s in plan.symbols:
            if ki.symbol_extends(s.node):
                continue  # a derived symbol inherits its parent's footprint
            current = ki.get_property(s.node, "Footprint") or ""
            item = current.split(":", 1)[-1]
            match = fp_names.get(ki.sanitize_name(item).lower()) if item else None
            if match:
                s.footprint = match
            elif len(plan.footprints) == 1:
                s.footprint = plan.footprints[0].name
                if item:
                    plan.warnings.append(
                        f"{s.name} pointed to \"{current}\": linked to {s.footprint}")
            elif plan.footprints:
                plan.warnings.append(f"{s.name}: footprint to choose manually "
                                     f"({', '.join(fp_names.values())})")

    # ================================================ copy between libraries
    def plan_from_library(self, src: Library, comp: Component, reference: str,
                          source: Optional[SourceInfo] = None, archive: str = "") -> ImportPlan:
        """Plan importing the ``comp`` items of the ``src`` library into this
        importer's library."""
        plan = ImportPlan(archive=Path(archive or reference), reference=reference,
                          source=source or SourceInfo(), from_library=src.name)
        present = src.present(comp)
        if not (present.symbols or present.footprints):
            raise ArchiveError(f"{reference} is no longer in library {src.name}")
        for name in present.footprints:
            node = parse_file(src.fp_dir / f"{name}.kicad_mod")
            plan.footprints.append(FootprintItem(name, node, model=src.model_file(node)))
        if present.symbols:
            lib = src.load_symbols()
            plan.symbol_lib_version = ki.lib_version(lib)
            extends = {ki.symbol_name(n): ki.symbol_extends(n) for n in ki.top_symbols(lib)}
            wanted = set()
            for name in present.symbols:   # with the symbols they derive from
                while name in extends and name not in wanted:
                    wanted.add(name)
                    name = extends[name]
            fps = set(present.footprints)
            for node in ki.top_symbols(lib):
                if ki.symbol_name(node) in wanted:
                    item = SymbolItem(ki.symbol_name(node), copy.deepcopy(node))
                    link = (ki.get_property(node, "Footprint") or "").split(":", 1)[-1]
                    if link in fps:
                        item.footprint = link
                    plan.symbols.append(item)
        self.check_conflicts(plan)
        return plan

    def check_conflicts(self, plan: ImportPlan) -> None:
        """(Re)compute the plan's conflicts with the target library."""
        for item in plan.symbols + plan.footprints:
            item.conflict = None
        existing_syms = {}
        if self.lib.sym_file.exists():
            for n in ki.top_symbols(self.lib.load_symbols()):
                existing_syms[ki.symbol_name(n)] = n
        for s in plan.symbols:
            if s.name in existing_syms:
                s.conflict = "identical" if same_item(existing_syms[s.name],
                                                      self._final_symbol(plan, s)) else "different"
        for f in plan.footprints:
            path = self.lib.fp_dir / f"{f.name}.kicad_mod"
            if path.exists():
                try:
                    old = parse_file(path)
                    f.conflict = "identical" if same_item(old, self._final_fp(f)) else "different"
                except (SExprError, ValueError):
                    f.conflict = "different"

    # ======================================================== transformation
    def _final_symbol(self, plan: ImportPlan, s: SymbolItem) -> Node:
        node = copy.deepcopy(s.node)
        if s.footprint:
            ki.set_property(node, "Footprint", f"{self.lib.name}:{s.footprint}")
        return node

    def _final_fp(self, f: FootprintItem, model_path: Optional[Path] = None) -> Node:
        node = copy.deepcopy(f.node)
        if f.model is not None:
            target = model_path or (self.lib.model_dir / f.model.name)
            ki.set_model(node, self.lib.model_ref(target))
        return node

    # ============================================================ application
    def apply(self, plan: ImportPlan) -> ImportResult:
        """Write the plan into the library. Every item in conflict must have a
        ``resolution``. A 3D file is only overwritten together with the footprint it
        belongs to: otherwise, a different file of the same name gets a free name."""
        if plan.unresolved():
            raise ValueError("conflicts to resolve first: "
                             + ", ".join(x.name for x in plan.unresolved()))
        for item in plan.items:
            if item.resolution is not None and item.resolution not in POLICIES:
                raise ValueError(f"unknown policy: {item.resolution}")
        lib = self.lib
        res = ImportResult(plan, library=lib.name)
        comp = res.component
        lib.begin()
        existing_fps = set(lib.footprint_names())
        existing_syms = set(lib.symbol_names())

        # 1) Footprints (and any renames, to carry over to the symbols).
        fp_rename: Dict[str, str] = {}
        for f in plan.footprints:
            name = f.name
            policy = f.resolution if f.conflict == "different" else None
            if f.conflict == "identical":
                res.skipped.append(f"footprint {name} (already present, identical)")
                comp.footprints.append(name)
                if f.model is not None:
                    comp.models.append(f.model.name)
                continue
            if policy == "skip":
                res.skipped.append(f"footprint {name} (already exists, kept)")
                continue
            if policy == "rename":
                name = free_item_name(name, existing_fps)
                fp_rename[f.name] = name
            model_path = None
            if f.model is not None:
                model_path = lib.add_model(f.model, f.model.name, overwrite=(policy == "replace"))
                res.written.append(f"3D model {model_path.name}")
                comp.models.append(model_path.name)
            node = self._final_fp(f, model_path)
            ki.rename_footprint(node, name)
            lib.write_footprint(node, name)
            existing_fps.add(name)
            comp.footprints.append(name)
            res.written.append(f"footprint {lib.name}:{name}")

        # 2) Symbols.
        to_write: List[Node] = []
        to_replace: List[str] = []
        sym_rename: Dict[str, str] = {}
        for s in plan.symbols:
            policy = s.resolution if s.conflict == "different" else None
            if s.conflict == "identical":
                res.skipped.append(f"symbol {s.name} (already present, identical)")
                comp.symbols.append(s.name)
                continue
            if policy == "skip":
                res.skipped.append(f"symbol {s.name} (already exists, kept)")
                continue
            if s.footprint in fp_rename:
                s.footprint = fp_rename[s.footprint]
            node = self._final_symbol(plan, s)
            name = s.name
            if policy == "replace":
                to_replace.append(name)
            elif policy == "rename":
                name = free_item_name(name, existing_syms)
                ki.rename_symbol(node, name)
                sym_rename[s.name] = name
            existing_syms.add(name)
            comp.symbols.append(name)
            to_write.append(node)
            res.written.append(f"symbol {lib.name}:{name}"
                               + (f" -> {lib.name}:{s.footprint}" if s.footprint else ""))
        for node in to_write:  # renamed parents: update the derived symbols
            parent = ki.symbol_extends(node)
            if parent in sym_rename:
                ki.set_extends(node, sym_rename[parent])
        if to_write:
            lib.write_symbols(to_write, plan.symbol_lib_version, to_replace)

        res.backup_dir = lib.last_backup_dir
        if res.backup_dir:
            res.backup_text = lib.display(res.backup_dir)
        lib.log({
            "action": "copy" if plan.from_library else "import",
            "archive": plan.archive.name,
            "archive_path": str(plan.archive) if plan.sha256 else None,
            "sha256": plan.sha256,
            "from_library": plan.from_library,
            "reference": plan.reference,
            "source": plan.source.source,
            "source_label": plan.source.label,
            "distributor": plan.source.distributor,
            "confidence": round(plan.source.confidence, 2),
            "items": comp.to_dict(),
            "written": res.written,
            "skipped": res.skipped,
            "warnings": plan.warnings,
            "choices": {x.name: x.resolution for x in plan.items if x.conflict == "different"},
            "backup": str(res.backup_dir) if res.backup_dir else None,
        })
        return res


def free_item_name(name: str, taken: set) -> str:
    """``name`` with the first suffix (``_1``, ``_2``...) not in ``taken``."""
    i = 1
    while f"{name}_{i}" in taken:
        i += 1
    return f"{name}_{i}"


def import_archive(archive: Path, library: Library, cli: Optional[KicadCli] = None,
                   policy: str = "replace") -> ImportResult:
    """Analyse and import in one go, the same choice for every conflict (scripts, tests)."""
    imp = Importer(library, cli)
    plan = imp.analyze(archive)
    try:
        plan.resolve(policy)
        return imp.apply(plan)
    finally:
        plan.cleanup()
