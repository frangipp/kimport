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
import filecmp
from pathlib import Path
from typing import Dict, List, Optional

from kimport.importing import pinout
from kimport.importing.archive import ArchiveError
from kimport.importing.plan import POLICIES, FootprintItem, ImportPlan, ImportResult, SymbolItem
from kimport.importing.reader import read_archive
from kimport.importing.sources import SourceInfo
from kimport.kicad import items as ki
from kimport.kicad.kicadcli import KicadCli
from kimport.kicad.sexpr import Node, QStr, SExprError, parse_file
from kimport.libraries.library import Component, Library, same_item


class Importer:
    """Compares a plan with a library, then writes it there."""

    def __init__(self, library: Library, cli: Optional[KicadCli] = None):
        self.lib = library
        self.cli = cli or KicadCli(None)

    # ================================================================ analysis
    def analyze(self, archive: Path) -> ImportPlan:
        plan = read_archive(archive, self.cli)
        try:
            self.check_conflicts(plan)
            return plan
        except Exception:
            plan.cleanup()
            raise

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
        for item in plan.items:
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
            if f.left_out:
                continue
            path = self.lib.fp_dir / f"{f.name}.kicad_mod"
            if path.exists():
                try:
                    old = parse_file(path)
                    f.conflict = "identical" if same_item(old, self._final_fp(f)) else "different"
                except (SExprError, ValueError):
                    f.conflict = "different"
        for m in plan.models:
            path = self.lib.model_dir / m.name
            if path.exists():
                m.conflict = ("identical" if filecmp.cmp(m.file, path, shallow=False)
                              else "different")

    # ======================================================== transformation
    def _final_symbol(self, plan: ImportPlan, s: SymbolItem) -> Node:
        node = copy.deepcopy(s.node)
        if s.footprint:
            ki.set_property(node, "Footprint", f"{self.lib.name}:{s.footprint}")
        return node

    def _final_fp(self, f: FootprintItem, model_path: Optional[Path] = None) -> Node:
        node = copy.deepcopy(f.node)
        if f.model is not None:
            target = model_path or (self.lib.model_dir / f.model_name)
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
        res = ImportResult(plan, library=self.lib.name)
        with self.lib.change(f"{'Copy' if plan.from_library else 'Import'} of {plan.reference}"):
            self._write_models(plan, res)
            renamed = self._write_footprints(plan, res)
            self._write_symbols(plan, res, renamed)
            self._log(plan, res)
        return res

    def _write_models(self, plan: ImportPlan, res: ImportResult) -> None:
        """Write the 3D files that come back by themselves. The footprints of the plan follow a
        file that got another name."""
        lib = self.lib
        for m in plan.models:
            policy = m.resolution if m.conflict == "different" else None
            if m.conflict == "identical":
                res.skipped.append(f"3D model {m.name} (already present, identical)")
                res.component.models.append(m.name)
                continue
            if policy == "skip":
                res.skipped.append(f"3D model {m.name} (already exists, kept)")
                continue
            path = lib.add_model(m.file, m.name, overwrite=(policy == "replace"))
            res.component.models.append(path.name)
            res.written.append(f"3D model {path.name}")
            if path.name != m.name:
                old, new = lib.model_ref(lib.model_dir / m.name), lib.model_ref(path)
                for node in (x for f in plan.footprints for x in ki.footprint_models(f.node)):
                    if str(node[1]) == old:
                        node[1] = QStr(new)

    def _write_footprints(self, plan: ImportPlan, res: ImportResult) -> Dict[str, str]:
        """Write the footprints and their 3D models. Returns the footprints that got another
        name, which the symbols must follow."""
        lib, comp = self.lib, res.component
        existing_fps = set(lib.footprint_names())
        fp_rename: Dict[str, str] = {}
        for f in plan.footprints:
            if f.left_out:
                continue
            name = f.name
            policy = f.resolution if f.conflict == "different" else None
            if f.conflict == "identical":
                res.skipped.append(f"footprint {name} (already present, identical)")
                comp.footprints.append(name)
                if f.model is not None and f.model_name not in comp.models:
                    comp.models.append(f.model_name)
                continue
            if policy == "skip":
                res.skipped.append(f"footprint {name} (already exists, kept)")
                continue
            if policy == "rename":
                name = free_item_name(name, existing_fps)
                fp_rename[f.name] = name
            model_path = None
            if f.model is not None:
                model_path = lib.add_model(f.model, f.model_name, overwrite=(policy == "replace"))
                if model_path.name not in comp.models:      # footprints may share it
                    res.written.append(f"3D model {model_path.name}")
                    comp.models.append(model_path.name)
            node = self._final_fp(f, model_path)
            ki.rename_footprint(node, name)
            lib.write_footprint(node, name)
            existing_fps.add(name)
            comp.footprints.append(name)
            res.written.append(f"footprint {lib.name}:{name}")
        return fp_rename

    def _write_symbols(self, plan: ImportPlan, res: ImportResult,
                       fp_rename: Dict[str, str]) -> None:
        lib, comp = self.lib, res.component
        existing_syms = set(lib.symbol_names())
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

    def _log(self, plan: ImportPlan, res: ImportResult) -> None:
        """Add the import to the history of the library."""
        self.lib.log({
            "action": ("restore" if plan.from_version else "copy" if plan.from_library
                       else "import"),
            "archive": plan.archive.name,
            "archive_path": str(plan.archive) if plan.sha256 else None,
            "sha256": plan.sha256,
            "from_library": plan.from_library,
            "reference": plan.reference,
            "source": plan.source.source,
            "source_label": plan.source.label,
            "distributor": plan.source.distributor,
            "confidence": round(plan.source.confidence, 2),
            "items": res.component.to_dict(),
            "written": res.written,
            "skipped": res.skipped,
            "warnings": plan.warnings + pinout.unlinked(plan) + pinout.errors(plan),
            "choices": {x.name: x.resolution for x in plan.items if x.conflict == "different"},
        })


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
