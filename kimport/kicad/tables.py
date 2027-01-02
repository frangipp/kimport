"""KiCad's own settings files that kimport edits: the library tables (sym-lib-table,
fp-lib-table) and the lists of favourite libraries. The original is copied to
``*.kimport-bak`` before each change."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Set

from kimport.files import atomic_write, norm_path
from kimport.kicad import variables as kv
from kimport.kicad.sexpr import Node, QStr, dumps, find_all, get_value, head, parse_file

SCOPES = ("project", "global")
TABLES = (("sym-lib-table", "sym_lib_table"), ("fp-lib-table", "fp_lib_table"))
TABLE_DESCR = "Personal library (kimport)"  # "(kimport)" identifies our entries
# Favourite libraries (pinned at the top of the lists in the KiCad editors):
# in the .kicad_pro for the project, in kicad_common.json for the global tables.
PIN_KEYS = {"project": ("libraries", "pinned_symbol_libs", "pinned_footprint_libs"),
            "global": ("session", "pinned_symbol_libs", "pinned_fp_libs")}


class Row(NamedTuple):
    """One library of a table."""
    name: str
    kind: str                              # "KiCad", "Legacy", "Database"...
    uri: str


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

    def rows(self, variables: Dict[str, str], skip: Callable[[str], bool] = lambda uri: False,
             _seen: Optional[Set[str]] = None) -> Iterator[Row]:
        """The libraries of the table, and of the tables it includes (``(type "Table")``, since
        KiCad 10). An included table that is missing or damaged is left out, and so are those to ``skip``."""
        seen = _seen if _seen is not None else set()
        seen.add(norm_path(self.path))
        for lib in find_all(self.load(), "lib"):
            row = Row(*(str(get_value(lib, k) or "") for k in ("name", "type", "uri")))
            if row.kind.lower() != "table":
                yield row
                continue
            path = None if skip(row.uri) else kv.resolve(row.uri, variables)
            if path is None or norm_path(path) in seen or not path.is_file():
                continue
            try:
                yield from LibTable(path, self.root_name).rows(variables, skip, seen)
            except (OSError, ValueError):
                continue

    def leads_to(self, name: str, target: Path, variables: Dict[str, str]) -> bool:
        """Does the library ``name`` of the table use this file or folder, however its path is
        written?"""
        try:
            return any(r.name == name and _same(kv.resolve(r.uri, variables), target)
                       for r in self.rows(variables))
        except (OSError, ValueError):
            return False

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

    def remove(self, name: str, only_kimport: bool = False, target: Optional[Path] = None,
               variables: Optional[Dict[str, str]] = None) -> bool:
        """``only_kimport``: leave an entry that kimport did not make, unless it uses the file
        or folder ``target``."""
        table = self.load()

        def ours(lib: Node) -> bool:
            return str(get_value(lib, "descr")).endswith("(kimport)") or (
                target is not None
                and _same(kv.resolve(str(get_value(lib, "uri")), variables or {}), target))

        keep = [c for c in table if not (
            head(c) == "lib" and str(get_value(c, "name")) == name
            and (not only_kimport or ours(c)))]
        if len(keep) == len(table):
            return False
        self._save(keep)
        return True

    def _save(self, table: Node) -> None:
        if self.path.exists():
            shutil.copy2(self.path, self.path.with_name(self.path.name + ".kimport-bak"))
        atomic_write(self.path, _dump_table(table))


def _same(a: Optional[Path], b: Path) -> bool:
    return a is not None and norm_path(a) == norm_path(b)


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
