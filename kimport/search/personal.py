"""Search in a folder of KiCad libraries chosen by the user, for example the global libraries of
a team, or in one symbol file. The folder is only read, with its sub-folders:

* the symbols are in ``.kicad_sym`` files;
* the footprints are found by their name in the ``.pretty`` folders, then in those of KiCad;
* the 3D models are found by the path in the footprint, then by the name of the file.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Tuple

from kimport.files import norm_path
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node, SExprError, dumps, parse, parse_file
from kimport.search.found import PERSONAL, Found, SearchError, best, matches, write_archive

MAX_FILES = 50_000                      # a whole disk was chosen, not a folder of libraries
MODELS = (".step", ".stp", ".wrl")      # the best first
_NAME = re.compile(r'\(symbol\s+"((?:[^"\\]|\\.)*)"')
_VARIABLE = re.compile(r"\$[{(](\w+)[})]")


def short_name(path: str) -> str:
    """Name of a folder, or of a library given by its file."""
    return Path(path).stem if _is_file(path) else Path(path).name


def _is_file(path: str) -> bool:
    return path.lower().endswith(".kicad_sym")


class Entry(NamedTuple):
    name: str
    footprint: str                      # "Package_SO:SOIC-8"
    description: str
    datasheet: str


class _Files(NamedTuple):
    symbols: List[Path]
    footprints: Dict[str, List[Path]]   # by name of the file, in small letters
    models: Dict[str, Path]


class PersonalLibrary:
    def __init__(self, path: str, label: str, own: FrozenSet[str] = frozenset(),
                 kicad_footprints: Optional[Path] = None, kicad_models: Optional[Path] = None):
        """``own``: symbol files (normalised paths) searched as libraries of kimport already."""
        self.file = Path(path) if _is_file(path) else None      # the only symbols to search
        self.folder = self.file.parent if self.file else Path(path)
        self.label, self.own = label, own
        self.kicad_footprints, self.kicad_models = kicad_footprints, kicad_models
        self._entries: Dict[Path, Tuple[tuple, List[Entry]]] = {}   # what was read, by file

    def _files(self) -> _Files:
        if not self.folder.is_dir():
            raise SearchError(f"the folder {self.folder} was not found")
        if self.file and not self.file.is_file():
            raise SearchError(f"the file {self.file} was not found")
        out, count = _Files([], {}, {}), 0
        for root, folders, names in os.walk(self.folder):
            # Hidden folders: .git, and .kimport with its backups.
            folders[:] = sorted(f for f in folders if not f.startswith("."))
            count += len(names)
            if count > MAX_FILES:
                raise SearchError(f"{self.folder} holds more than {MAX_FILES} files: choose the "
                                  "folder of the libraries only")
            for name in sorted(names):
                path, kind = Path(root, name), os.path.splitext(name)[1].lower()
                if kind == ".kicad_sym" and not self.file:
                    out.symbols.append(path)
                elif kind == ".kicad_mod":
                    out.footprints.setdefault(path.stem.lower(), []).append(path)
                elif kind in MODELS:
                    out.models.setdefault(name.lower(), path)
        return out._replace(symbols=[self.file]) if self.file else out

    def describe(self) -> str:
        files = self._files()
        if not files.symbols:
            raise SearchError("no .kicad_sym file here: nothing can be found")
        return ", ".join(f"{n} {name}{'s' if n > 1 else ''}" for n, name in (
            (len(files.symbols), "symbol file"),
            (sum(map(len, files.footprints.values())), "footprint"),
            (len(files.models), "3D model")) if n)

    # ================================================================ search
    def search(self, text: str) -> List[Found]:
        files = self._files()
        out, unreadable = [], []
        for path in files.symbols:
            if norm_path(path) in self.own:
                continue
            try:
                changed, entries = path.stat().st_mtime, self._read(path, text)
            except (OSError, ValueError, SExprError):
                unreadable.append(path.name)
                continue
            library = path.relative_to(self.folder).with_suffix("").as_posix()
            for e in entries:
                if not matches(text, e.name):
                    continue
                date = changed
                footprint = self._footprint(files, e.footprint)[0] if e.footprint else None
                if footprint is not None:
                    date = max(date, footprint.stat().st_mtime)
                out.append(Found(
                    PERSONAL, f"{self.label}/{library}:{e.name}", e.name,
                    origin=f"{self.label}: {path.stem}", package=e.footprint.split(":", 1)[-1],
                    description=e.description, datasheet=e.datasheet, page=str(path), date=date,
                    contents="symbol, footprint" if footprint is not None else "symbol"))
        if unreadable and not out:              # one bad file must not hide the other ones
            raise SearchError(f"unreadable: {', '.join(unreadable[:3])}")
        return best(text, out)

    def _read(self, path: Path, text: str) -> List[Entry]:
        """The symbols of a file. It is parsed only if one of its names can match."""
        stat = path.stat()
        state, entries = self._entries.get(path, (None, []))
        if state == (stat.st_mtime_ns, stat.st_size):
            return entries
        content = path.read_text(encoding="utf-8-sig")
        if not any(matches(text, name) for name in _NAME.findall(content)):
            return []
        nodes = {ki.symbol_name(n): n for n in ki.top_symbols(parse(content))}
        entries = [_entry(name, nodes) for name in nodes]
        self._entries[path] = (stat.st_mtime_ns, stat.st_size), entries
        return entries

    # ================================================================ archive
    def holds(self, found: Found) -> bool:
        return found.ident.startswith(self.label + "/")

    def fetch(self, found: Found, folder: Path) -> Path:
        path, name = Path(found.page), found.reference
        try:
            lib = parse_file(path)
            nodes = {ki.symbol_name(n): n for n in ki.top_symbols(lib)}
        except (OSError, ValueError, SExprError) as e:
            raise SearchError(f"{path} is unreadable: {e}") from e
        if name not in nodes:
            raise SearchError(f"{name} is no longer in {path}")
        wanted = _entry(name, nodes).footprint      # before the parent is changed
        try:
            symbol = ki.standalone_symbol(name, nodes.__getitem__)
        except KeyError as e:
            raise SearchError(f"{name} derives from {e}, which is not in {path}") from e
        out = ki.new_symbol_lib(ki.lib_version(lib))
        out.append(symbol)
        files = {ki.sanitize_name(name) + ".kicad_sym": dumps(out)}
        note = "this symbol has no footprint: choose one in the schematic"
        if wanted:
            mine = self._files()
            footprint, note = self._footprint(mine, wanted)
            if footprint is not None:
                files[footprint.name] = footprint
                note = self._add_model(files, footprint, mine)
        return write_archive(folder, found, note, files)

    def _footprint(self, files: _Files, wanted: str) -> Tuple[Optional[Path], str]:
        """File of the footprint "Library:Name", or None and what to tell the user."""
        group, _, name = wanted.rpartition(":")
        found = files.footprints.get(name.lower(), [])
        same = [p for p in found if p.parent.name.lower() == f"{group}.pretty".lower()]
        if same:
            return same[0], ""
        if group and self.kicad_footprints is not None:
            path = self.kicad_footprints / f"{group}.pretty" / f"{name}.kicad_mod"
            if path.is_file():
                return path, ""
        if len(found) == 1:             # KiCad may know the folder under another name
            return found[0], ""
        return None, (f"the footprint {wanted} is in several folders: choose one in the schematic"
                      if found else f"the footprint {wanted} was not found")

    def _add_model(self, files: dict, footprint: Path, mine: _Files) -> str:
        """Returns what to tell the user."""
        try:
            models = ki.footprint_models(parse_file(footprint))
        except (OSError, ValueError, SExprError) as e:
            raise SearchError(f"{footprint} is unreadable: {e}") from e
        if not models:
            return ""
        path = self._model(str(models[0][1]).replace("\\", "/"), footprint, mine)
        if path is None:
            return f"the 3D model {ki.model_basename(models[0])} was not found"
        files[path.name] = path
        return ""

    def _model(self, written: str, footprint: Path, mine: _Files) -> Optional[Path]:
        def value(m) -> str:
            if m.group(1) in os.environ:
                return os.environ[m.group(1)]
            kicad = self.kicad_models if m.group(1).endswith("3DMODEL_DIR") else None
            return str(kicad) if kicad is not None else m.group(0)

        path = Path(footprint.parent, _VARIABLE.sub(value, written))    # absolute: kept as it is
        for kind in MODELS:
            if path.with_suffix(kind).is_file():
                return path.with_suffix(kind)
            named = mine.models.get((path.stem + kind).lower())
            if named is not None:
                return named
        return None


def _entry(name: str, nodes: Dict[str, Node]) -> Entry:
    """A derived symbol takes from its parent what it does not say itself."""
    said: Dict[str, str] = {}
    node, seen = nodes.get(name), set()
    while node is not None and ki.symbol_name(node) not in seen:
        seen.add(ki.symbol_name(node))
        for key, text in ki.properties(node).items():
            if text and text != "~":
                said.setdefault(key, text)
        node = nodes.get(ki.symbol_extends(node) or "")
    return Entry(name, said.get("Footprint", ""),
                 said.get("Description") or said.get("ki_description", ""),
                 said.get("Datasheet", ""))
