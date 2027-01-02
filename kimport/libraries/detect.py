"""Finds the KiCad libraries that the user already has, and how their folders are arranged, to
fill in the settings in place of the user. Only reads.

Two places are looked at: the library tables of KiCad (the project, then the global one), which
give the names and the paths, and a folder chosen by the user. The libraries that come with KiCad
or with its package manager are left out: an update would replace what kimport writes there.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

from kimport.files import is_inside, norm_path
from kimport.kicad import items as ki
from kimport.kicad import variables as kv
from kimport.kicad.tables import SCOPES, TABLES, LibTable
from kimport.libraries import registration
from kimport.libraries.library import Library
from kimport.libraries.profile import (BY_TYPE, DEFAULT_LAYOUT, LAYOUTS, LibraryProfile,
                                       display_path)

MAX_FILES = 50_000                         # a whole disk was chosen, not a folder of libraries
MODELS = (".step", ".stp", ".stpz", ".wrl")
# Usual names of a folder of 3D models, besides the ones made from the name of the library.
MODEL_FOLDERS = ("3dmodels", "3dshapes", "3d", "3d_models", "3d-models", "3d models", "models",
                 "packages3d")
_TEXT = r'"((?:[^"\\]|\\.)*)"'
_SYMBOL = re.compile(r"\(symbol\s+" + _TEXT)
_UNIT = re.compile(r"(.*)_\d+_\d+$", re.S)
_LINK = re.compile(r'\(property\s+"Footprint"\s+' + _TEXT)
# What comes with KiCad. KICAD_3RD_PARTY, without a number, is a folder of the user.
_STOCK = re.compile(r"\$[{(]KICAD\d+_(?:SYMBOL_DIR|FOOTPRINT_DIR|3DMODEL_DIR|TEMPLATE_DIR"
                    r"|3RD_PARTY[})]/+(?:symbols|footprints|3dmodels)/)|\$[{(]KISYS")


@dataclass
class Found:
    """A library that the user has."""
    name: str
    symbols: Optional[Path] = None         # None: it has none yet
    footprints: Optional[Path] = None
    scope: str = ""                        # the table of KiCad it is in, if any
    profile: Optional[LibraryProfile] = None      # the settings that fit, if kimport can use it
    symbol_count: int = 0
    footprint_count: int = 0
    models: str = ""                       # where its 3D models are, to show
    notes: List[str] = field(default_factory=list)    # to check before it is added
    refused: str = ""                      # why kimport cannot use it

    @property
    def files(self) -> List[str]:
        return [norm_path(p) for p in (self.symbols, self.footprints) if p is not None]


class _Symbols(NamedTuple):
    count: int
    links_to: str                          # the library of most of their footprints


class _Shapes(NamedTuple):
    """The 3D models of the footprints of a folder."""
    count: int                             # footprints
    folders: Counter                       # (folder, as it is written) -> models that are there
    lost: int                              # footprints that do not find their model
    names: set                             # file names, in small letters


def detect(project_dir: Optional[Path] = None, folder: Optional[Path] = None) -> List[Found]:
    """The libraries of KiCad, then those of ``folder`` that are not in its tables."""
    look = _Detector(project_dir)
    found = look.in_kicad()
    if folder is not None:
        found = look.in_folder(Path(folder), found)
    for f in found:
        look.complete(f)
    return sorted(found, key=lambda f: (bool(f.refused), f.name.lower()))


class _Detector:
    def __init__(self, project_dir: Optional[Path]):
        self.project = Path(project_dir) if project_dir else None
        self.variables = kv.read(self.project)
        self._symbols: Dict[Path, _Symbols] = {}

    # ------------------------------------------------------------ where
    def in_kicad(self) -> List[Found]:
        out: Dict[str, Found] = {}
        for scope in SCOPES:
            here: Dict[str, Found] = {}
            for (fname, root), part in zip(TABLES, ("symbols", "footprints")):
                for name, kind, uri in self._rows(scope, fname, root):
                    if name in out:        # the project comes first, as in KiCad
                        continue
                    f = here.setdefault(name, Found(name, scope=scope))
                    path = kv.resolve(uri, self.variables)
                    if kind.lower() != "kicad":
                        f.refused = f"kimport cannot write in this format: {kind}"
                    elif path is None:
                        f.refused = f"unknown path variable: {uri}"
                    elif not path.exists():
                        f.refused = f"not found: {path}"
                    else:
                        setattr(f, part, path)
            out.update(here)
        found = list(out.values())
        for f in found:
            # Its footprints are in another library: one name for both is needed for now.
            other = out.get(self._linked(f)) if f.symbols and not f.footprints else None
            if other is not None and other.footprints and not f.refused:
                f.refused = (f"its footprints are in the library {other.name}: kimport needs the "
                             "same name in KiCad for the symbols and the footprints")
        return found

    def _rows(self, scope: str, fname: str, root: str) -> Iterable[Tuple[str, str, str]]:
        try:
            folder = registration.tables_folder(
                Library(LibraryProfile(), self.project), scope)
            rows = list(LibTable(folder / fname, root).rows(self.variables, skip=_is_stock))
        except (OSError, ValueError):      # no table there, or a damaged one
            return []
        return [r for r in rows if not _is_stock(r.uri)]

    def in_folder(self, folder: Path, known: List[Found]) -> List[Found]:
        """``known`` and the libraries of the folder, with its sub-folders. The ones of KiCad
        that are somewhere else are left out: the user chose where to look."""
        if not folder.is_dir():
            raise ValueError(f"the folder {folder} was not found")
        symbols, footprints = self._walk(folder)
        taken = {n for f in known for n in f.files}
        here = {norm_path(p) for p in symbols + footprints}
        out = [f for f in known if here.intersection(f.files)]
        symbols = [p for p in symbols if norm_path(p) not in taken]
        pairs: Dict[Path, Path] = {}
        free = [p for p in footprints if norm_path(p) not in taken]

        def pair(fits: Callable[[Path, Path], bool]) -> None:
            for s in symbols:
                if s in pairs:
                    continue
                fitting = [p for p in free if fits(s, p)]
                if fitting:                # the nearest one
                    pairs[s] = max(fitting, key=lambda p: len(os.path.commonprefix(
                        [s.parts, p.parts])))
                    free.remove(pairs[s])

        pair(lambda s, p: p.stem.lower() == s.stem.lower())
        pair(lambda s, p: p.stem == self._read(s).links_to)
        if len(symbols) == len(free) == 1 and not pairs:
            pairs[symbols[0]] = free.pop()
        for s in symbols:
            f = Found(s.stem, s, pairs.get(s))
            if f.footprints is None:
                others = [p for p in footprints if p.stem == self._read(s).links_to]
                if s.is_file() and others:
                    f.refused = (f"its footprints are in {others[0].name}, with the ones of "
                                 "another library: kimport needs one footprint folder for each")
            elif f.footprints.stem.lower() != s.stem.lower():
                # The links of the symbols start with the name of the library in KiCad.
                f.name = self._read(s).links_to or f.footprints.stem
                f.notes.append(f"{s.name} and {f.footprints.name} are taken as one library")
            out.append(f)
        return out + [Found(p.stem, None, p) for p in free]

    @staticmethod
    def _walk(folder: Path) -> Tuple[List[Path], List[Path]]:
        """Symbol files (or folders), footprint folders."""
        symbols: List[Path] = []
        footprints: List[Path] = []
        count = 0
        for root, folders, names in os.walk(folder):
            count += len(names)
            if count > MAX_FILES:
                raise ValueError(f"{folder} holds more than {MAX_FILES} files: choose the folder "
                                 "of the libraries only")
            here = Path(root)
            if here.suffix.lower() == ".pretty":
                footprints.append(here)
            if here.suffix.lower() == ".kicad_symdir":
                symbols.append(here)
                folders[:] = []
                continue
            # Hidden folders: .git, .history, and .kimport with its versions.
            folders[:] = sorted(f for f in folders
                                if not f.startswith(".") and not f.endswith("-backups"))
            symbols += [here / n for n in sorted(names) if n.lower().endswith(".kicad_sym")]
        return symbols, footprints

    # ------------------------------------------------------------ what
    def _read(self, path: Path) -> _Symbols:
        """A symbol file. Searched, not parsed: some have thousands of symbols."""
        if path not in self._symbols:
            try:
                text = path.read_text(encoding="utf-8-sig")
            except (OSError, ValueError):
                text = ""
            names = _SYMBOL.findall(text)
            known = set(names)
            units = sum(1 for m in map(_UNIT.match, names) if m and m[1] in known)
            links = Counter(x.split(":", 1)[0] for x in _LINK.findall(text) if ":" in x)
            self._symbols[path] = _Symbols(len(names) - units,
                                           links.most_common(1)[0][0] if links else "")
        return self._symbols[path]

    def _linked(self, f: Found) -> str:
        return self._read(f.symbols).links_to if f.symbols and f.symbols.is_file() else ""

    def _shapes(self, pretty: Optional[Path]) -> _Shapes:
        count, folders, lost, names = 0, Counter(), 0, set()
        for p in sorted(pretty.glob("*.kicad_mod")) if pretty else ():
            count += 1
            try:
                text = p.read_text(encoding="utf-8-sig")
            except (OSError, ValueError):
                continue
            missing = False
            for written in ki.model_paths(text):
                if _is_stock(written):
                    continue
                written = written.replace("\\", "/")
                path = kv.resolve(written, self.variables)
                names.add(written.rsplit("/", 1)[-1].lower())
                if path is None or not path.is_file():
                    missing = True
                elif not _is_stock(path.as_posix()):
                    folders[path.parent, written.rpartition("/")[0]] += 1
            lost += missing
        return _Shapes(count, folders, lost, names)

    def complete(self, f: Found) -> None:
        """What the library holds, and the settings that fit."""
        if f.refused:
            return
        if f.symbols and f.symbols.is_dir():
            f.refused = "one file per symbol (.kicad_symdir): kimport cannot write in it yet"
            return
        # Only one of the two is in KiCad, but the other one is there too.
        for part, path, end in (("footprints", f.symbols, ".pretty"),
                                ("symbols", f.footprints, ".kicad_sym")):
            if getattr(f, part) is None and path.with_suffix(end).exists():
                setattr(f, part, path.with_suffix(end))
        shapes = self._shapes(f.footprints)
        f.symbol_count = self._read(f.symbols).count if f.symbols else 0
        f.footprint_count = shapes.count
        try:
            f.profile = self._profile(f, shapes)
        except ValueError as e:
            f.refused = str(e)

    def _profile(self, f: Found, shapes: _Shapes) -> LibraryProfile:
        parts = [p for p in (f.symbols, f.footprints) if p is not None]
        try:
            root = Path(os.path.commonpath([p.parent for p in parts]))
        except ValueError:                 # Windows: two drives
            root = None
        if root is not None and f.symbols is None and root.name.lower() == "footprints":
            root = root.parent
        elif root is not None and f.footprints is None and root.name.lower() == "symbols":
            root = root.parent
        if root is None or _too_wide(root):
            raise ValueError("its symbols and its footprints are too far apart: kimport needs "
                             "one folder that holds both")
        by_type = any(p.parent != root for p in parts)
        new = LAYOUTS[BY_TYPE] if by_type else DEFAULT_LAYOUT

        def profile(at: Path, models: str, written: str = "") -> LibraryProfile:
            def part(path: Optional[Path], key: str) -> str:
                return new[key] if path is None else _template(
                    path.relative_to(at).as_posix(), f.name)

            p = LibraryProfile(f.name, str(at), part(f.symbols, "symbols"),
                               part(f.footprints, "footprints"), models,
                               kicad_name=f.name, model_path=written)
            if f.scope:
                p.scope = f.scope
                try:
                    p.favorite = registration.is_pinned(Library(p, self.project), f.scope)
                except (OSError, ValueError):      # damaged settings of KiCad
                    p.favorite = False
            return p

        out = None
        folder, written = self._model_folder(f, root, shapes)
        if folder is not None:
            at = root
            if not is_inside(norm_path(folder), norm_path(root)) and not _too_wide(root.parent):
                at = root.parent           # for example libs/mine/ beside libs/3d/
            if is_inside(norm_path(folder), norm_path(at)):
                out = profile(at, _template(folder.relative_to(at).as_posix(), f.name), written)
                if out.problems():
                    out = None
            f.models = display_path(folder, self.project)
        if out is None:
            out = profile(root, new["models"])
            place = display_path(Library(out).model_dir, self.project)
            f.notes.append(f"its 3D models are in {f.models}, which kimport cannot use yet: the "
                           f"next ones will go in {place}" if folder is not None else
                           f"no 3D model found: the next ones will go in {place}")
        elif shapes.lost:
            f.notes.append(f"the 3D model of {shapes.lost} footprint(s), out of {shapes.count}, is "
                           "not found from this project")
        for path, what, key in ((f.symbols, "symbol file", 0), (f.footprints, "footprint folder", 1)):
            if path is None:
                f.notes.append(f"no {what}: {Library(out).paths()[key].name} will be made")
        problems = out.problems()
        if problems:
            raise ValueError(" ; ".join(problems))
        return out

    def _model_folder(self, f: Found, root: Path, shapes: _Shapes
                      ) -> Tuple[Optional[Path], str]:
        """The folder of most 3D models, and how the footprints write it if that is not relative
        to the project. Else, a folder with a usual name that has models."""
        if shapes.folders:
            totals: Counter = Counter()
            for (folder, _), n in shapes.folders.items():
                totals[folder] += n
            best = totals.most_common(1)[0][0]
            written = Counter({w: n for (folder, w), n in shapes.folders.items()
                               if folder == best}).most_common(1)[0][0]
            return best, written if "$" in written or os.path.isabs(written) else ""
        own = [f.name.lower() + end for end in ("3d", "_3d", "-3d", ".3dshapes", "_3dmodels")]
        for usual in (own, MODEL_FOLDERS):
            for base in dict.fromkeys((root, *(p.parent for p in (f.symbols, f.footprints) if p))):
                for folder in _sub_folders(base):
                    if folder.name.lower() not in usual:
                        continue
                    for place in (*(d for d in _sub_folders(folder) if d.name.lower() in own),
                                  folder):
                        files = {p.name.lower() for p in place.iterdir()
                                 if p.suffix.lower() in MODELS}
                        if files & shapes.names or (files and (usual is own or place != folder)):
                            return place, ""
        return None, ""


def _sub_folders(folder: Path) -> List[Path]:
    try:
        return sorted(p for p in folder.iterdir() if p.is_dir())
    except OSError:
        return []


def _is_stock(uri: str) -> bool:
    """Does this path lead to what comes with KiCad, or with its package manager?"""
    text = uri.replace("\\", "/").lower()
    return bool(_STOCK.match(uri)) or "/share/kicad/" in text or "/sharedsupport/" in text \
        or re.search(r"/3rdparty/(symbols|footprints|3dmodels)/", text) is not None


def _too_wide(root: Path) -> bool:
    """A whole drive, or a folder that holds the one of the user."""
    return root == root.parent or is_inside(norm_path(Path.home()), norm_path(root))


def _template(path: str, name: str) -> str:
    """``symbols/Power.kicad_sym`` -> ``symbols/{name}.kicad_sym``: the files follow the library
    if the user gives it another name."""
    ends = ("", ".kicad_sym", ".pretty", ".3dshapes", "3D")
    return "/".join("{name}" + part[len(name):]
                    if part.startswith(name) and part[len(name):] in ends else part
                    for part in path.split("/"))
