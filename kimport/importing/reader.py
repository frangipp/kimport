"""Reads an archive or a component folder into a plan: extracts it, detects where it comes
from, converts the old formats if needed, and links symbols, footprints and 3D models."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Dict

from kimport.files import file_sha256
from kimport.importing.archive import ArchiveError, Inventory, extract_zip, inventory
from kimport.importing.plan import FootprintItem, ImportPlan, SymbolItem
from kimport.importing.sources import detect, guess_reference
from kimport.kicad import items as ki
from kimport.kicad.kicadcli import KicadCli, KicadCliError
from kimport.kicad.sexpr import Node, SExprError, parse_file


def read_archive(archive: Path, cli: KicadCli) -> ImportPlan:
    """Plan of the content of ``archive``. Its conflicts are not known yet."""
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
        _load_symbols(plan, inv, work, cli)
        _load_footprints(plan, inv, work, cli)
        _link_models(plan, inv)
        _link_symbols(plan)
        if not plan.symbols and not plan.footprints:
            raise ArchiveError("nothing to import: " + ("; ".join(plan.warnings)
                                                        or "unreadable KiCad files"))
        return plan
    except Exception:
        tmp.cleanup()
        raise


def _load_symbols(plan: ImportPlan, inv: Inventory, work: Path,
                  cli: KicadCli) -> None:
    files = inv.of("symbol")
    if not files and inv.of("legacy_symbol"):
        if not cli.available:
            plan.warnings.append("legacy symbol (.lib): kicad-cli is needed "
                                 "to convert it, symbol skipped")
            return
        files = []
        for i, f in enumerate(inv.of("legacy_symbol")):
            try:
                files.append(cli.upgrade_symbol_lib(f, work / "conv" / f"sym{i}.kicad_sym"))
                plan.converted = True
            except KicadCliError as e:
                plan.warnings.append(f"cannot convert {f.name}: {e}")
    seen: Dict[str, Node] = {}
    version = "0"
    for f in files:
        if cli.available:
            try:
                f = cli.upgrade_symbol_lib(f, work / "conv" / ("up_" + f.name))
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


def _load_footprints(plan: ImportPlan, inv: Inventory, work: Path,
                     cli: KicadCli) -> None:
    files = inv.of("footprint")
    legacy = inv.of("legacy_footprint")
    if not files and legacy:
        if not cli.available:
            plan.warnings.append("legacy footprint (.mod): kicad-cli is needed "
                                 "to convert it, footprint skipped")
            return
        files = legacy
    if files and cli.available:
        try:
            files = cli.upgrade_footprints(files, work / "conv" / "fp.pretty")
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


def _link_models(plan: ImportPlan, inv: Inventory) -> None:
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


def _link_symbols(plan: ImportPlan) -> None:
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
