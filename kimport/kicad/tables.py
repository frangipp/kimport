"""KiCad's own settings files that kimport edits: the library tables (sym-lib-table,
fp-lib-table) and the lists of favourite libraries. The original is copied to
``*.kimport-bak`` before each change."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import List, Optional

from kimport.files import atomic_write
from kimport.kicad.sexpr import Node, QStr, dumps, find_all, get_value, head, parse_file

SCOPES = ("project", "global")
TABLES = (("sym-lib-table", "sym_lib_table"), ("fp-lib-table", "fp_lib_table"))
TABLE_DESCR = "Personal library (kimport)"  # "(kimport)" identifies our entries
# Favourite libraries (pinned at the top of the lists in the KiCad editors):
# in the .kicad_pro for the project, in kicad_common.json for the global tables.
PIN_KEYS = {"project": ("libraries", "pinned_symbol_libs", "pinned_footprint_libs"),
            "global": ("session", "pinned_symbol_libs", "pinned_fp_libs")}


class LibTable:
    """KiCad library table (sym-lib-table / fp-lib-table)."""

    def __init__(self, path: Path, root_name: str, create: bool = False):
        self.path = path
        self.root_name = root_name
        self.create = create

    def load(self) -> Node:
        if not self.path.exists():
            if self.create:  # a project table is optional: create it
                return [self.root_name, ["version", "7"]]
            raise FileNotFoundError(
                f"{self.path} not found: start KiCad once to "
                f"create the global library tables.")
        node = parse_file(self.path)
        if head(node) != self.root_name:
            raise ValueError(f"{self.path.name} is not a {self.root_name} table")
        return node

    def names(self) -> List[str]:
        return [str(get_value(l, "name")) for l in find_all(self.load(), "lib")]

    def uri(self, name: str) -> Optional[str]:
        for lib in find_all(self.load(), "lib"):
            if str(get_value(lib, "name")) == name:
                return str(get_value(lib, "uri"))
        return None

    def add(self, name: str, uri: str, descr: str = "") -> str:
        table = self.load()
        for lib in find_all(table, "lib"):
            if str(get_value(lib, "name")) == name:
                if str(get_value(lib, "uri")) == uri:
                    return "already present"
                for c in lib:
                    if head(c) == "uri":
                        c[1] = QStr(uri)
                self._save(table)
                return "updated"
        table.append(["lib", ["name", QStr(name)], ["type", QStr("KiCad")],
                      ["uri", QStr(uri)], ["options", QStr("")], ["descr", QStr(descr)]])
        self._save(table)
        return "added"

    def remove(self, name: str, only_kimport: bool = False) -> bool:
        table = self.load()
        keep = [c for c in table if not (
            head(c) == "lib" and str(get_value(c, "name")) == name
            and (not only_kimport or str(get_value(c, "descr")).endswith("(kimport)")))]
        if len(keep) == len(table):
            return False
        self._save(keep)
        return True

    def _save(self, table: Node) -> None:
        if self.path.exists():
            shutil.copy2(self.path, self.path.with_name(self.path.name + ".kimport-bak"))
        atomic_write(self.path, _dump_table(table))


def set_pinned(path: Path, scope: str, name: str, pinned: bool = True) -> bool:
    """Add ``name`` to (or remove it from) the favourite symbol and footprint
    libraries in a KiCad settings file. Returns True if the file changed.

    KiCad keeps these settings in memory: if the project is open and its settings
    change before it is closed, KiCad rewrites the file with its old list. So
    kimport repeats the operation at every registration.
    """
    section, sym_key, fp_key = PIN_KEYS[scope]
    data = json.loads(path.read_text(encoding="utf-8"))
    sec = data.setdefault(section, {})
    changed = False
    for key in (sym_key, fp_key):
        libs = sec.setdefault(key, [])
        if pinned and name not in libs:
            libs.append(name)
            changed = True
        elif not pinned and name in libs:
            libs.remove(name)
            changed = True
    if changed:
        shutil.copy2(path, path.with_name(path.name + ".kimport-bak"))
        atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return changed


def _dump_table(table: Node) -> str:
    # Same compact format as KiCad's own: one line per library.
    lines = [f"({table[0]}"]
    for c in table[1:]:
        if isinstance(c, list) and head(c) == "lib":
            lines.append("  (lib " + "".join(
                dumps(x).strip() if isinstance(x, list) else str(x) for x in c[1:]) + ")")
        elif isinstance(c, list):
            lines.append("  " + dumps(c).strip())
        else:
            lines.append("  " + str(c))
    lines.append(")")
    return "\n".join(lines) + "\n"
