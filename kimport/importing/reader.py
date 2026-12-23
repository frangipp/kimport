"""Reads an archive or a component folder into a plan: extracts it, detects where it comes
from, converts the old formats if needed, and links symbols, footprints and 3D models."""

from __future__ import annotations

import html.entities
import re
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List

from kimport.files import file_sha256
from kimport.importing.archive import ArchiveError, Inventory, extract_zip, inventory
from kimport.importing.plan import FootprintItem, ImportPlan, SymbolItem
from kimport.importing.sources import declared, detect, guess_reference
from kimport.importing.vrml import scale_of
from kimport.kicad import items as ki
from kimport.kicad.kicadcli import KicadCli, KicadCliError
from kimport.kicad.sexpr import Node, SExprError, parse_file


SHORTEST = 6          # letters and digits that two names must share to be linked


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
        origin = declared(inv)
        plan = ImportPlan(archive=archive, _tmp=tmp,
                          reference=origin.reference if origin else guess_reference(archive.name),
                          source=origin.source if origin else detect(archive.name, inv),
                          sha256=file_sha256(archive) if archive.is_file() else None)
        if origin and origin.note:
            plan.warnings.append(origin.note)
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
    for i, f in enumerate(files):
        if cli.available:
            try:                      # two folders may hold files of the same name
                f = cli.upgrade_symbol_lib(f, work / "conv" / f"up{i}_{f.name}")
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
        name = ki.sanitize_name(_plain(f.stem) if f.stem else name)
        if name in seen:
            continue
        ki.rename_footprint(node, name)
        seen[name] = FootprintItem(name, node)
    plan.footprints = list(seen.values())


def _plain(stem: str) -> str:
    """Some archives write ``+`` as ``&plus_`` in the name of a file."""
    return re.sub(r"&(\w+?)_", lambda m: html.entities.html5.get(
        m.group(1) + ";", m.group(0)), stem)


def _key(name: str) -> str:
    """Letters and digits only, to compare names written in different ways."""
    return re.sub(r"[\W_]", "", name).lower()


def _package(footprint: str) -> str:
    """Name without the density of the pads: X-L, X-M and X-N are the same part as X."""
    return re.sub(r"[-_][LMN]$", "", footprint)


def _alike(a: str, b: str) -> bool:
    """One of the names is inside the other: SAMTEC_TFM-104-02 and TFM-104-02."""
    short, long = sorted((_key(a), _key(b)), key=len)
    return len(short) >= SHORTEST and short in long


def _link_models(plan: ImportPlan, inv: Inventory) -> None:
    """STEP models first. A VRML model is only used for a footprint that has no STEP: KiCad
    shows it, but leaves it out of the STEP file of the board."""
    steps = _not_empty(plan, inv.of("model"))
    _link(plan, steps)
    known = {m.stem.lower() for m in steps}
    _link(plan, [m for m in _not_empty(plan, inv.of("model_wrl"))
                 if m.stem.lower() not in known])
    told = set()
    for fp in plan.footprints:
        if fp.model is None or fp.model.suffix.lower() != ".wrl":
            continue
        if not ki.is_scaled(fp.node):
            ki.scale_model(fp.node, fp.model.name, scale_of(fp.model))
        if fp.model not in told:
            told.add(fp.model)
            plan.warnings.append(f"no STEP model for {fp.name}: {fp.model.name} (VRML) is used, "
                                 "KiCad shows it in 3D but leaves it out of STEP exports")


def _not_empty(plan: ImportPlan, files: List[Path]) -> List[Path]:
    for m in files:
        if not m.stat().st_size:
            plan.warnings.append(f"3D model {m.name} is empty: not imported")
    return [m for m in files if m.stat().st_size]


def _link(plan: ImportPlan, files: List[Path]) -> None:
    """Give one of ``files`` to each footprint that has no model yet."""
    if not files:
        return
    lonely = [fp for fp in plan.footprints if fp.model is None]
    by_stem: Dict[str, Path] = {}      # one file for a model given as .step and .stp
    for m in files:
        by_stem.setdefault(m.stem.lower(), m)
    for fp in lonely:
        names = [Path(ki.model_basename(m)).stem for m in ki.footprint_models(fp.node)]
        names += [fp.name, _package(fp.name)]        # the path in the footprint, then its name
        fp.model = next((by_stem[n.lower()] for n in names if n.lower() in by_stem), None)

    def left() -> Dict[str, Path]:
        used = {fp.model for fp in plan.footprints}
        return {stem: m for stem, m in by_stem.items() if m not in used}

    lonely = [fp for fp in lonely if fp.model is None]
    if len(left()) == 1 and len({_package(fp.name) for fp in lonely}) == 1:
        (only,) = left().values()                    # one part, one model
        for fp in lonely:
            fp.model = only
    free = left()
    keys = [_key(stem) for stem in free]
    for fp in lonely:
        alike = [stem for stem in free if _alike(stem, _package(fp.name))]
        if fp.model is None and alike:
            best = max(alike, key=lambda stem: len(_key(stem)))
            if keys.count(_key(best)) == 1:          # not two files that only differ by a dash
                fp.model = free[best]
    for m in left().values():
        plan.warnings.append(f"3D model {m.name} is not linked to a footprint")


def _link_symbols(plan: ImportPlan) -> None:
    fp_names = {f.name.lower(): f.name for f in plan.footprints}
    for s in plan.symbols:
        if ki.symbol_extends(s.node):
            continue  # a derived symbol inherits its parent's footprint
        current = ki.get_property(s.node, "Footprint") or ""
        item = current.split(":", 1)[-1]
        match = fp_names.get(ki.sanitize_name(item).lower()) if item else None
        alike = [f.name for f in plan.footprints if _alike(s.name, f.name)]
        if not match and len(plan.footprints) > 1 and len(alike) == 1:
            match = alike[0]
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
