"""Backups made by the versions of kimport that had no history: before each change, a copy of the
files it was about to change, in ``.kimport/backups/<date>``.

:func:`read_backups` finds back what the library held after each of these changes, to begin the
history (``versions.py``) with them. The backups are only read."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, Tuple

from kimport.kicad.sexpr import parse_file
from kimport.libraries.versions import FOOTPRINT, MODEL, SYMBOL, Tree

if TYPE_CHECKING:
    from kimport.libraries.versions import Versions

STAMP = "%Y%m%d-%H%M%S-%f"                     # name of a folder


def read_backups(versions: "Versions", now: Tree) -> List[Tuple[str, str, Tree]]:
    """(date, change, what the library held after it), oldest first. The first one is what it
    held before every change. Empty if there is no backup of this library.

    From the last change to the first one: before a change, the library held what is in its
    backup, less what the change added."""
    lib = versions.lib
    folders = []
    if (lib.meta_dir / "backups").is_dir():
        for folder in (lib.meta_dir / "backups").iterdir():
            try:
                folders.append((datetime.strptime(folder.name, STAMP), folder))
            except ValueError:                 # not made by kimport
                continue
    entries = {re.split(r"[\\/]", e.get("backup") or "")[-1]: e for e in lib.history()}
    out: List[Tuple[str, str, Tree]] = []
    tree = now
    for date, folder in sorted(folders, reverse=True):
        # Several libraries may share the folder.
        sym_file, fp_dir, model_dir = (folder / p.relative_to(lib.root) for p in lib.paths())
        if not any(p.exists() for p in (sym_file, fp_dir, model_dir)):
            continue
        entry = entries.get(folder.name, {})
        out.append((date.isoformat(timespec="seconds"), _text(entry), tree))
        tree = dict(tree)
        if sym_file.is_file():
            try:
                symbols = versions.symbols(parse_file(sym_file), store=True)
            except (OSError, ValueError):      # damaged: as after the change
                symbols = None
            if symbols is not None:
                tree = {k: x for k, x in tree.items() if k[0] != SYMBOL}
                tree.update(((SYMBOL, n), x) for n, x in symbols.items())
        saved = {(FOOTPRINT, p.stem): versions._keep(
                     versions.footprint_content(p.read_bytes(), moved=True), True)
                 for p in _files(fp_dir) if p.suffix == ".kicad_mod"}
        saved.update(((MODEL, p.name), versions._keep(p.read_bytes(), True))
                     for p in _files(model_dir))
        for key in _added(entry):
            if key not in saved:
                tree.pop(key, None)
        tree.update(saved)
    if out:
        out.append((out[-1][0], "", tree))
    return out[::-1]


def _files(folder: Path) -> List[Path]:
    return [p for p in folder.iterdir() if p.is_file()] if folder.is_dir() else []


def _text(entry: Dict) -> str:
    what = entry.get("reference") or entry.get("archive") or ""
    action = entry.get("action", "import" if what else "")
    if action == "remove":
        items = entry.get("items") or {}
        names = items.get("symbols") or items.get("footprints") or items.get("models") or []
        return "Removal of " + short_list(names)
    return f"{'Copy' if action == 'copy' else 'Import'} of {what}" if what else "Another change"


def _added(entry: Dict) -> List[Tuple[str, str]]:
    """Footprints and 3D models written by an import."""
    out = []
    for line in entry.get("written", ()):
        m = re.match(r"footprint [^:]+:(.+)$|3D model (.+)$", line)
        if m:
            out.append((FOOTPRINT, m.group(1)) if m.group(1) else (MODEL, m.group(2)))
    return out


def short_list(names: List[str], most: int = 3) -> str:
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")
