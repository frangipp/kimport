"""Small drawings of symbols and footprints, made by ``kicad-cli`` (SVG).

Items already in a library are drawn from the library files. Items of a staged
import are not written yet: they are drawn from a temporary copy of the plan.
Drawings are cached until the file they come from changes.
"""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path
from typing import Dict, Optional, Tuple

from . import kicad_items as ki
from .importer import ImportPlan
from .kicadcli import KicadCli
from .library import Library
from .sexpr import dumps


class Previewer:
    def __init__(self, cli: KicadCli):
        self.cli = cli
        self._tmp = tempfile.TemporaryDirectory(prefix="kimport_preview_")
        self._cache: Dict[Tuple, bytes] = {}
        self._staged: Dict[int, Tuple[Path, Path]] = {}   # plan id -> (.kicad_sym, .pretty)
        self._count = 0
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.cli.available

    def _out_dir(self) -> Path:
        with self._lock:
            self._count += 1
            return Path(self._tmp.name) / f"out{self._count}"

    def _draw(self, kind: str, library: Path, name: str) -> bytes:
        return self.cli.export_svg(kind, library, name, self._out_dir()).read_bytes()

    def library_item(self, lib: Library, kind: str, name: str) -> bytes:
        """SVG of a symbol or footprint stored in ``lib``."""
        src = lib.sym_file if kind == "symbol" else lib.fp_dir / f"{name}.kicad_mod"
        key = (kind, str(src), name, src.stat().st_mtime_ns)
        if key not in self._cache:
            self._cache[key] = self._draw(kind, lib.sym_file if kind == "symbol" else lib.fp_dir,
                                          name)
        return self._cache[key]

    def staged_item(self, plan: ImportPlan, kind: str, name: str) -> bytes:
        """SVG of a symbol or footprint of a plan (not written yet)."""
        key = ("staged", id(plan), kind, name)
        if key not in self._cache:
            sym_file, pretty = self._plan_files(plan)
            self._cache[key] = self._draw(kind, sym_file if kind == "symbol" else pretty, name)
        return self._cache[key]

    def _plan_files(self, plan: ImportPlan) -> Tuple[Path, Path]:
        if id(plan) not in self._staged:
            base = Path(self._tmp.name) / f"plan{id(plan)}"
            pretty = base / "staged.pretty"
            pretty.mkdir(parents=True, exist_ok=True)
            lib = ki.new_symbol_lib()
            ki.set_lib_version(lib, plan.symbol_lib_version)
            lib.extend(s.node for s in plan.symbols)
            sym_file = base / "staged.kicad_sym"
            sym_file.write_text(dumps(lib), encoding="utf-8")
            for f in plan.footprints:
                (pretty / f"{f.name}.kicad_mod").write_text(dumps(f.node), encoding="utf-8")
            self._staged[id(plan)] = (sym_file, pretty)
        return self._staged[id(plan)]

    def forget(self, plan: Optional[ImportPlan] = None) -> None:
        """Drop the cached drawings (of one plan, or all)."""
        if plan is None:
            self._cache.clear()
            self._staged.clear()
            return
        self._staged.pop(id(plan), None)
        self._cache = {k: v for k, v in self._cache.items()
                       if not (k[0] == "staged" and k[1] == id(plan))}

    def close(self) -> None:
        self._cache.clear()
        self._tmp.cleanup()
