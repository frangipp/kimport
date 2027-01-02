"""An import before it is written: the items read, their conflicts, and the choices made."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Any, List, Optional

from kimport.importing import pinout
from kimport.importing.sources import SourceInfo
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node
from kimport.libraries.library import Component

STEP_EXTENSIONS = (".step", ".stp")      # in any case
POLICIES = ("replace", "rename", "skip")
_SIZES = {"L": "smaller pads", "M": "larger pads"}      # IPC-7351: least, most, and N for nominal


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
    left_out: bool = False                # the user does not want it

    @property
    def model_name(self) -> str:
        """Name that the 3D file gets in the library. A STEP file always ends with ``.step``."""
        name = self.new_model_name or (self.model.name if self.model else "")
        path = PurePath(name)
        return path.stem + ".step" if path.suffix.lower() in STEP_EXTENSIONS else name


@dataclass
class ModelItem:
    """A 3D file that comes back by itself, without a footprint to write with it."""
    name: str
    file: Path
    conflict: Optional[str] = None
    resolution: Optional[str] = None


@dataclass
class ImportPlan:
    archive: Path                         # original archive (may no longer exist)
    reference: str
    source: SourceInfo
    symbols: List[SymbolItem] = field(default_factory=list)
    footprints: List[FootprintItem] = field(default_factory=list)
    models: List[ModelItem] = field(default_factory=list)     # see ``restore.py``
    symbol_lib_version: str = ki.DEFAULT_SYMBOL_LIB_VERSION
    warnings: List[str] = field(default_factory=list)
    converted: bool = False
    sha256: Optional[str] = None
    from_library: Optional[str] = None    # copied from this library
    from_version: str = ""                # comes back from this version of the library
    standard: Any = None                  # standard.fixes.State, once standardized
    _tmp: Optional[tempfile.TemporaryDirectory] = None

    @property
    def items(self) -> list:
        return [*self.symbols, *self.footprints, *self.models]

    def footprint_of(self, symbol: SymbolItem) -> Optional[FootprintItem]:
        """The footprint of this import that a symbol is linked to. A derived symbol may have its
        own."""
        name = symbol.footprint or (ki.get_property(symbol.node, "Footprint") or
                                    "").split(":", 1)[-1]
        return next((f for f in self.footprints if f.name == name), None)

    def linked(self) -> List[FootprintItem]:
        """The footprints that a symbol is linked to, in the order of the archive."""
        used = [self.footprint_of(s) for s in self.symbols]
        return [f for f in self.footprints if any(f is u for u in used)]

    def pad_sizes(self, footprint: FootprintItem) -> str:
        """What makes X-L and X-M different from X, when the import has both."""
        base, letter = footprint.name[:-2], footprint.name[-1:]
        if footprint.name[-2:-1] in ("-", "_") and letter in _SIZES and any(
                f.name in (base, base + "-N", base + "_N") for f in self.footprints):
            return _SIZES[letter]
        return ""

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
            c = "  [left out]" if f.left_out else f"  [{f.conflict}]" if f.conflict else ""
            lines.append(f"  Footprint {f.name} -> 3D {f.model_name or '(none)'}{c}")
        for w in self.warnings + pinout.unlinked(self):
            lines.append(f"  ! {w}")
        errors = pinout.errors(self)
        for e in ([pinout.TITLE] if errors else []) + errors:
            lines.append(f"  ✗ {e}")
        return "\n".join(lines)


@dataclass
class ImportResult:
    plan: ImportPlan
    written: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    library: str = ""
    component: Component = field(default_factory=Component)  # items present after the import

    def summary(self) -> str:
        done = "restored" if self.plan.from_version else "imported"
        lines = [f"{self.plan.reference} {done} into {self.library}."]
        lines += [f"  + {w}" for w in self.written]
        lines += [f"  = {s}" for s in self.skipped]
        return "\n".join(lines)
