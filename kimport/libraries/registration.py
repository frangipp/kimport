"""Puts a library in the tables and the favourites of KiCad, or takes it out."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, Optional

from kimport.kicad.env import config_dir
from kimport.kicad.tables import PIN_KEYS, SCOPES, TABLE_DESCR, TABLES, LibTable, set_pinned
from kimport.libraries.library import Library


def table_uri(lib: Library, p: Path, scope: str) -> str:
    """URI for a library table. The project table uses ``${KIPRJMOD}`` (the
    project folder), the global table an absolute path."""
    if scope == "project":
        rel = lib.project_relative(p)
        if rel is not None:
            return "${KIPRJMOD}" if rel == "." else "${KIPRJMOD}/" + rel
    return Path(os.path.abspath(p)).as_posix()


def tables_folder(lib: Library, scope: str) -> Path:
    if scope == "global":
        return config_dir()
    if lib.project_dir is None:
        raise ValueError("no project folder configured: cannot add to the project tables")
    return lib.project_dir


def register(lib: Library, scope: Optional[str] = None, table_dir: Optional[Path] = None,
             favorite: Optional[bool] = None) -> Dict[str, str]:
    """Register the library in the project tables or in KiCad's global tables
    (by default: the profile's settings), and pin it as a favourite (or unpin
    it) according to ``favorite``.

    Returns {file: "added" | "updated" | "already present", "favorite": ...}.
    KiCad must reload the project (or be restarted for the global table).
    """
    scope = scope or lib.profile.scope
    favorite = lib.profile.favorite if favorite is None else favorite
    if scope not in SCOPES:
        raise ValueError(f"unknown scope: {scope}")
    folder = table_dir or tables_folder(lib, scope)
    lib.ensure()
    result = {}
    for (fname, root_name), target in zip(TABLES, (lib.sym_file, lib.fp_dir)):
        table = LibTable(folder / fname, root_name, create=(scope == "project"))
        if table.leads_to(lib.name, target, lib.variables):    # the user wrote it another way
            result[fname] = "already present"
        else:
            result[fname] = table.add(lib.name, table_uri(lib, target, scope), TABLE_DESCR)
    settings = settings_file(lib, scope)
    if settings is not None:
        changed = set_pinned(settings, scope, lib.name, favorite)
        result["favorite"] = ("added" if favorite else "removed") if changed else \
            ("already present" if favorite else "no")
    return result


def sync_kicad(lib: Library) -> Dict[str, str]:
    """Apply the profile's integration settings: registration in the right
    table (and removal from the other one), favourite. Returns the changes."""
    out: Dict[str, str] = {}
    keep = lib.profile.scope if lib.profile.kicad else None
    for scope in SCOPES:
        if scope == keep:
            continue
        try:
            if unregister(lib, scope):
                out[f"{scope} tables"] = "removed"
        except (OSError, ValueError):
            pass
    if keep:
        out.update(register(lib))
    return out


def settings_file(lib: Library, scope: str) -> Optional[Path]:
    """File where KiCad stores the favourites: the project's .kicad_pro, or
    kicad_common.json for the global tables (None if it does not exist)."""
    if scope == "global":
        f = config_dir() / "kicad_common.json"
        return f if f.is_file() else None
    if lib.project_dir is None:
        return None
    pros = sorted(lib.project_dir.glob("*.kicad_pro"))
    same = [p for p in pros if p.stem == lib.project_dir.name]
    return (same or pros or [None])[0]


def is_registered(lib: Library) -> bool:
    """Is the library in KiCad the way the profile asks (right table, right
    address, favourite)?"""
    scope = lib.profile.scope
    try:
        folder = tables_folder(lib, scope)
        if not all(LibTable(folder / fname, root).leads_to(lib.name, target, lib.variables)
                   for (fname, root), target in zip(TABLES, (lib.sym_file, lib.fp_dir))):
            return False
        return settings_file(lib, scope) is None or is_pinned(lib, scope) == lib.profile.favorite
    except (OSError, ValueError):
        return False


def is_pinned(lib: Library, scope: str) -> bool:
    settings = settings_file(lib, scope)
    if settings is None:
        return False
    section, sym_key, fp_key = PIN_KEYS[scope]
    sec = json.loads(settings.read_text(encoding="utf-8")).get(section, {})
    return all(lib.name in sec.get(k, []) for k in (sym_key, fp_key))


def unregister(lib: Library, scope: str = "project", table_dir: Optional[Path] = None,
               name: Optional[str] = None, any_maker: bool = False) -> bool:
    """Remove an entry created by kimport (and its favourite). Returns True if a
    table was changed. ``any_maker``: also an entry made by the user, if it uses the files of
    the library: they are about to go somewhere else."""
    folder = table_dir or tables_folder(lib, scope)
    changed = False
    for (fname, root_name), target in zip(TABLES, (lib.sym_file, lib.fp_dir)):
        path = folder / fname
        if path.exists():
            changed |= LibTable(path, root_name).remove(
                name or lib.name, only_kimport=True, target=target if any_maker else None,
                variables=lib.variables)
    settings = settings_file(lib, scope)
    if settings is not None:
        set_pinned(settings, scope, name or lib.name, pinned=False)
    return changed
