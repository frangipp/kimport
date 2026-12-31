"""An import before it is written: the items read, their conflicts, and the choices made."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional

from kimport.importing.sources import SourceInfo
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node
from kimport.libraries.library import Component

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
    new_model_name: str = ""              # name of the 3D file in the library, if not its own

    @property
    def model_name(self) -> str:
        """Name that the 3D file gets in the library."""
        return self.new_model_name or (self.model.name if self.model else "")


@dataclass
class ImportPlan:
    archive: Path                         # original archive (may no longer exist)
    reference: str
    source: SourceInfo
    symbols: List[SymbolItem] = field(default_factory=list)
    footprints: List[FootprintItem] = field(default_factory=list)
    models: List[Path] = field(default_factory=list)   # 3D files that no footprint uses
    symbol_lib_version: str = ki.DEFAULT_SYMBOL_LIB_VERSION
    warnings: List[str] = field(default_factory=list)
    converted: bool = False
    sha256: Optional[str] = None
    from_library: Optional[str] = None    # copied from this library
    from_backup: str = ""                 # brought back from a backup: key of restore.Saved
    standard: Any = None                  # standard.fixes.State, once standardized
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
            lines.append(f"  Footprint {f.name} -> 3D {f.model_name or '(none)'}{c}")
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
        done = "restored" if self.plan.from_backup else "imported"
        lines = [f"{self.plan.reference} {done} into {self.library}."]
        lines += [f"  + {w}" for w in self.written]
        lines += [f"  = {s}" for s in self.skipped]
        if self.backup_dir:
            lines.append(f"  Backup: {self.backup_text or self.backup_dir}")
        return "\n".join(lines)
