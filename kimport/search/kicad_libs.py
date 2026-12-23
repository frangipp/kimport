"""Search in the libraries that come with KiCad.

They hold more than 20 000 symbols in 200 MB of text: a full parse would take minutes. The
files are cut with regular expressions instead, which is safe because KiCad always writes
them with the same indentation. Only the symbols that are imported are parsed.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional

from kimport.kicad import items as ki
from kimport.kicad.env import KICAD_VERSION, kicad_share
from kimport.kicad.sexpr import Node, dumps, find_all, parse
from kimport.search.found import KICAD, Found, SearchError, best, matches, write_archive

_TEXT = r'"((?:[^"\\]|\\.)*)"'
_SYMBOL = re.compile(r"^\t\(symbol " + _TEXT, re.M)
_PROPERTY = re.compile(r'^\t\t\(property "(Footprint|Datasheet|Description)" ' + _TEXT, re.M)
_VERSION = re.compile(r"\(version (\d+)\)")
_MODEL = re.compile(r'^\t\(model "\$\{\w+\}/([^"]+)"', re.M)


class Entry(NamedTuple):
    library: str
    name: str
    package: str                        # "Package_SO:SOIC-8"
    description: str
    datasheet: str


def _unquote(raw: str) -> str:
    return str(parse(f'(x "{raw}")')[1]) if "\\" in raw else raw


def _blocks(text: str) -> Dict[str, str]:
    """Text of each symbol of a library."""
    starts = list(_SYMBOL.finditer(text))
    out = {}
    for m in starts:
        end = text.find("\n\t)", m.end())
        out[_unquote(m.group(1))] = text[m.start():end + 3]
    return out


def _standalone(name: str, blocks: Dict[str, str]) -> Node:
    """The symbol. One that derives from another takes its drawing: a single symbol is
    imported, not the whole family."""
    node = parse(blocks[name])
    parent = ki.symbol_extends(node)
    if parent is None:
        return node
    whole = _standalone(parent, blocks)
    ki.rename_symbol(whole, name)
    for prop in find_all(node, "property"):
        old = next((p for p in find_all(whole, "property") if p[1] == prop[1]), None)
        if old is not None:
            old[:] = prop
        else:
            last = max((i for i, c in enumerate(whole) if c in find_all(whole, "property")),
                       default=1)
            whole.insert(last + 1, prop)
    return whole


class KicadLibraries:
    label = "KiCad libraries"

    def __init__(self, cli: Optional[Path]):
        share = kicad_share(cli)
        major = KICAD_VERSION.split(".")[0]

        def folder(variable: str, name: str) -> Optional[Path]:
            override = os.environ.get(f"KICAD{major}_{variable}")
            return Path(override) if override else share / name if share else None

        self.symbols = folder("SYMBOL_DIR", "symbols")
        self.footprints = folder("FOOTPRINT_DIR", "footprints")
        self.models = folder("3DMODEL_DIR", "3dmodels")
        self._index: Optional[List[Entry]] = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.symbols is not None and self.symbols.is_dir()

    def index(self) -> List[Entry]:
        """Every symbol of KiCad. Takes a few seconds the first time."""
        with self._lock:
            if self._index is None:
                if not self.available:
                    raise SearchError("the libraries of KiCad were not found")
                self._index = [e for f in sorted(self.symbols.glob("*.kicad_sym"))
                               for e in self._read(f)]
            return self._index

    @staticmethod
    def _read(path: Path) -> List[Entry]:
        out = []
        for name, block in _blocks(path.read_text(encoding="utf-8")).items():
            props = {k: _unquote(v) for k, v in _PROPERTY.findall(block)}
            sheet = props.get("Datasheet", "")
            out.append(Entry(path.stem, name, props.get("Footprint", ""),
                             props.get("Description", ""), sheet if sheet != "~" else ""))
        return out

    def search(self, text: str) -> List[Found]:
        return best(text, [
            Found(KICAD, f"{e.library}:{e.name}", e.name, origin=f"KiCad: {e.library}",
                  package=e.package.split(":", 1)[-1], description=e.description,
                  datasheet=e.datasheet, page=str(self.symbols / f"{e.library}.kicad_sym"),
                  contents="symbol, footprint" if e.package else "symbol")
            for e in self.index() if matches(text, e.name)])

    def fetch(self, found: Found, folder: Path) -> Path:
        library, name = found.ident.split(":", 1)
        text = (self.symbols / f"{library}.kicad_sym").read_text(encoding="utf-8")
        blocks = _blocks(text)
        if name not in blocks:
            raise SearchError(f"{found.ident} is no longer in the libraries of KiCad")
        lib = ki.new_symbol_lib(_VERSION.search(text).group(1))
        lib.append(_standalone(name, blocks))
        files = {f"{found.reference}.kicad_sym": dumps(lib)}
        package = next((e.package for e in self.index()
                        if f"{e.library}:{e.name}" == found.ident), "")
        note = "" if package else ("KiCad gives no footprint for this symbol: choose one in the "
                                   "schematic")
        if ":" in package:
            group, item = package.split(":", 1)
            path = self.footprints / f"{group}.pretty" / f"{item}.kicad_mod"
            if path.is_file():
                files[f"{item}.kicad_mod"] = path
                note = self._add_model(files, path)
            else:
                note = f"the footprint {package} was not found in KiCad"
        files = {member.replace("/", "_"): content for member, content in files.items()}
        return write_archive(folder, found, note, files)

    def _add_model(self, files: dict, footprint: Path) -> str:
        """Returns what to tell the user."""
        model = _MODEL.search(footprint.read_text(encoding="utf-8"))
        if model is None:
            return ""
        path = self.models / model.group(1)
        step = next((p for p in (path.with_suffix(".step"), path.with_suffix(".stp"), path)
                     if p.is_file()), None)
        if step is None:
            return "the 3D model is not installed with KiCad"
        files[step.name] = step
        return ""
