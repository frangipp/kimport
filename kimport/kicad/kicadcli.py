"""Calls to ``kicad-cli``, used as the official converter.

* ``kicad-cli sym upgrade``: legacy .lib or old .kicad_sym -> current format;
* ``kicad-cli fp upgrade``: folder of old footprints -> current format.

If kicad-cli cannot be found, the import goes on with the files as they are
(KiCad can read older versions), but the legacy formats (.lib/.mod) cannot be
converted.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional


class KicadCliError(Exception):
    pass


class KicadCli:
    def __init__(self, exe: Optional[Path]):
        self.exe = exe

    @property
    def available(self) -> bool:
        return self.exe is not None

    def _run(self, args: List[str], timeout: int = 120) -> None:
        if not self.exe:
            raise KicadCliError("kicad-cli not found")
        kwargs = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # no console window on Windows
        # stdin closed: without a console, the inherited handle may be invalid.
        proc = subprocess.run([str(self.exe), *args], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, errors="replace",
                              timeout=timeout, **kwargs)
        if proc.returncode != 0:
            raise KicadCliError((proc.stderr or proc.stdout or "").strip()
                                or f"kicad-cli failed (code {proc.returncode})")

    def upgrade_symbol_lib(self, src: Path, dst: Path) -> Path:
        """Convert ``src`` (.lib or .kicad_sym) to a .kicad_sym in the current format."""
        dst.parent.mkdir(parents=True, exist_ok=True)
        self._run(["sym", "upgrade", "--force", "--output", str(dst), str(src)])
        if not dst.is_file():
            raise KicadCliError(f"no file produced for {src.name}")
        return dst

    def upgrade_footprints(self, files: List[Path], out_dir: Path) -> List[Path]:
        """Convert .kicad_mod files (or a legacy .mod library) to the current format."""
        out_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="kimport_fp_") as tmp:
            src_dir = Path(tmp) / "src.pretty"
            src_dir.mkdir()
            sources = [f for f in files if f.suffix.lower() == ".mod"]  # holds several footprints
            for f in files:
                if f.suffix.lower() == ".kicad_mod":
                    shutil.copy2(f, src_dir / f.name)
            if any(src_dir.iterdir()):
                sources.append(src_dir)
            for i, src in enumerate(sources):
                # kicad-cli refuses an existing output folder, and writes nothing
                # (without an error) when its name does not end with .pretty.
                converted = Path(tmp) / f"out{i}.pretty"
                self._run(["fp", "upgrade", "--force", "--output", str(converted), str(src)])
                for f in converted.glob("*.kicad_mod"):
                    shutil.copy2(f, out_dir / f.name)
        return sorted(out_dir.glob("*.kicad_mod"))

    def export_glb(self, board: Path, dst: Path) -> Path:
        """The 3D view of a board (.kicad_pcb) and its components, as a GLB file. Raises an
        error if a 3D model cannot be read."""
        self._run(["pcb", "export", "glb", "--force", "--include-pads", "--include-silkscreen",
                   "--include-soldermask", "--output", str(dst), str(board)])
        if not dst.is_file():
            raise KicadCliError(f"no 3D view produced for {board.name}")
        return dst

    def export_svg(self, kind: str, library: Path, name: str, out_dir: Path) -> List[Path]:
        """Draw one symbol (``kind`` "symbol", from a .kicad_sym) or one footprint
        ("footprint", from a .pretty folder) as SVG files in the empty folder
        ``out_dir``: one per unit for a symbol."""
        out_dir.mkdir(parents=True, exist_ok=True)
        if kind == "symbol":
            self._run(["sym", "export", "svg", "--symbol", name, "--output", str(out_dir),
                       str(library)], timeout=60)
        else:
            self._run(["fp", "export", "svg", "--footprint", name, "--output", str(out_dir),
                       str(library)], timeout=60)
        found = [f for f in out_dir.glob("*.svg") if not f.stem.endswith("_demorgan")]
        found.sort(key=lambda f: (len(f.name), f.name))      # unit 10 after unit 9
        if not found:
            raise KicadCliError(f"no drawing produced for {name}")
        return found
