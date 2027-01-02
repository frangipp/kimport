"""The user's local libraries.

A library is described by a :class:`~kimport.libraries.profile.LibraryProfile`: a name, a root
folder and an editable layout (path templates relative to the root, where ``{name}`` is replaced
by the library name). By default::

    <root>/
      <name>.kicad_sym     all the symbols
      <name>.pretty/       one .kicad_mod file per footprint
      <name>.3dshapes/     3D models (.step)
      .kimport/            history of the imports, versions, trash

The 3D model paths written in the footprints are relative to the KiCad project
folder (KiCad resolves a relative path from the project folder). A library that was there before
kimport keeps its own way to write them (``model_path`` of its profile).

All writes are atomic (temporary file, then rename), and what the library held before a change
is kept in its versions (``versions.py``): see :meth:`Library.change`. The two operations that
only write names and paths again, ``relocate`` and ``relink_models``, copy the files in
``.kimport/backups`` instead.
"""

from __future__ import annotations

import contextlib
import filecmp
import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

from kimport.files import atomic_write, free_path, is_inside, norm_path
from kimport.kicad import items as ki
from kimport.kicad import variables as kv
from kimport.kicad.sexpr import Node, QStr, dumps, head, parse_file
from kimport.libraries.backups import short_list
from kimport.libraries.profile import LibraryProfile, display_path
from kimport.libraries.versions import APPLY, OUTSIDE, OUTSIDE_TEXT, Version, Versions


@dataclass
class Component:
    """Library items that make up one imported component."""
    symbols: List[str] = field(default_factory=list)
    footprints: List[str] = field(default_factory=list)
    models: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.symbols or self.footprints or self.models)

    def to_dict(self) -> Dict[str, List[str]]:
        return {"symbols": self.symbols, "footprints": self.footprints, "models": self.models}

    @classmethod
    def from_dict(cls, d: Optional[Dict]) -> "Component":
        d = d or {}
        return cls(list(d.get("symbols", [])), list(d.get("footprints", [])),
                   list(d.get("models", [])))


@dataclass
class Sizes:
    """Room taken on the disk by a library, in bytes."""
    symbols: int = 0
    footprints: int = 0
    models: int = 0
    history: int = 0                           # its versions
    leftovers: int = 0                         # backups and trash, for the whole root folder

    @property
    def files(self) -> int:
        return self.symbols + self.footprints + self.models


@dataclass
class Change:
    """What is written between two versions of the library."""
    text: str
    version: Optional[Version] = None          # once it is kept (None if nothing has changed)
    outside: Optional[Version] = None          # what had changed outside kimport before
    problem: str = ""                          # why the new version could not be kept


class Library:
    def __init__(self, profile: LibraryProfile, project_dir: Optional[Path] = None):
        self.profile = profile
        self.root = Path(profile.root).expanduser()
        self.name = profile.name
        self.project_dir = Path(project_dir).expanduser() if project_dir else None
        self._backup_dir: Optional[Path] = None
        self._variables: Optional[Dict[str, str]] = None
        self._change: Optional[Change] = None

    # ------------------------------------------------------------ paths
    @property
    def sym_file(self) -> Path:
        return self.root / self.profile.layout()["symbols"]

    @property
    def fp_dir(self) -> Path:
        return self.root / self.profile.layout()["footprints"]

    @property
    def model_dir(self) -> Path:
        return self.root / self.profile.layout()["models"]

    def paths(self) -> Tuple[Path, Path, Path]:
        """Symbol file, footprint folder, 3D model folder."""
        return self.sym_file, self.fp_dir, self.model_dir

    def sizes(self) -> Sizes:
        def size(path: Path) -> int:
            files = path.rglob("*") if path.is_dir() else [path]
            return sum(p.stat().st_size for p in files if p.is_file())

        def own(folder: Path) -> int:          # its files, not those of a library inside
            return sum(p.stat().st_size for p in folder.iterdir() if p.is_file()
                       ) if folder.is_dir() else 0

        return Sizes(size(self.sym_file), own(self.fp_dir), own(self.model_dir),
                     self.versions.size(),
                     size(self.meta_dir / "backups") + size(self.meta_dir / "trash"))

    @property
    def meta_dir(self) -> Path:
        return self.root / ".kimport"

    @property
    def history_file(self) -> Path:
        return self.meta_dir / f"{self.name}.history.jsonl"

    @property
    def versions(self) -> Versions:
        return Versions(self)

    def display(self, p: Path) -> str:
        return display_path(p, self.project_dir)

    def project_relative(self, p: Path) -> Optional[str]:
        """Path of ``p`` relative to the project folder (None if impossible)."""
        if self.project_dir is None:
            return None
        try:  # abspath rather than resolve: a network drive must not become a UNC path
            rel = os.path.relpath(os.path.abspath(p), os.path.abspath(self.project_dir))
        except ValueError:  # Windows: different drives
            return None
        return Path(rel).as_posix()

    @property
    def variables(self) -> Dict[str, str]:
        """Path variables of KiCad, for the project."""
        if self._variables is None:
            self._variables = kv.read(self.project_dir)
        return self._variables

    def _leads_to(self, text: str, target: Path) -> bool:
        path = kv.resolve(text, self.variables)
        return path is not None and norm_path(path) == norm_path(target)

    def model_ref(self, p: Path) -> str:
        """3D model path as written in the footprint: in the way of the library if it has one,
        else relative to the project when possible, otherwise absolute."""
        own = self.profile.model_path
        if own and is_inside(norm_path(p), norm_path(self.model_dir)) \
                and self._leads_to(own, self.model_dir):       # not if the folder has moved
            rel = Path(os.path.relpath(p, self.model_dir)).as_posix()
            return own if rel == "." else f"{own}/{rel}"
        return self.project_relative(p) or Path(os.path.abspath(p)).as_posix()

    # ------------------------------------------------------------ state
    def ensure(self) -> None:
        self.fp_dir.mkdir(parents=True, exist_ok=True)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        if not self.sym_file.exists():
            atomic_write(self.sym_file, dumps(ki.new_symbol_lib()))

    def load_symbols(self) -> Node:
        if not self.sym_file.exists():
            return ki.new_symbol_lib()
        return parse_file(self.sym_file)

    def symbol_names(self) -> List[str]:
        return [ki.symbol_name(s) for s in ki.top_symbols(self.load_symbols())]

    def footprint_names(self) -> List[str]:
        if not self.fp_dir.is_dir():
            return []
        return sorted(p.stem for p in self.fp_dir.glob("*.kicad_mod"))

    def present(self, comp: Component) -> Component:
        """Part of ``comp`` actually present in the library."""
        syms = set(self.symbol_names()) if comp.symbols else set()
        return Component([s for s in comp.symbols if s in syms],
                         [f for f in comp.footprints if (self.fp_dir / f"{f}.kicad_mod").is_file()],
                         [m for m in comp.models if (self.model_dir / m).is_file()])

    def model_file(self, fp: Node) -> Optional[Path]:
        """The library's 3D file used by a footprint."""
        for m in ki.footprint_models(fp):
            p = self.model_dir / ki.model_basename(m)
            if p.is_file():
                return p
        return None

    # ------------------------------------------------------------ versions and backups
    @contextlib.contextmanager
    def change(self, text: str) -> Iterator[Change]:
        """Everything written inside makes one version of the library. Inside another change,
        it is a part of it.

        What the library holds is kept first: if that fails, nothing is written. If the change
        fails halfway, what it has written is kept too."""
        if self._change is not None:
            yield self._change
            return
        self.ensure()
        change = Change(text, outside=self.versions.save(OUTSIDE, OUTSIDE_TEXT))
        self._change = change
        try:
            yield change
        finally:
            self._change = None
            try:
                change.version = self.versions.save(APPLY, change.text)
            except (OSError, ValueError) as e:     # found as an outside change the next time
                change.problem = str(e)

    def _backup(self, p: Path) -> None:
        if not p.exists():
            return
        if self._backup_dir is None:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            self._backup_dir = self.meta_dir / "backups" / stamp
        try:
            rel = p.relative_to(self.root)
        except ValueError:
            rel = Path(p.name)
        dst = self._backup_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)

    def begin(self) -> None:
        """One backup folder per operation (``relocate``, ``relink_models``)."""
        self._backup_dir = None
        self.ensure()

    # ------------------------------------------------------------ writes
    def write_symbols(self, symbols: List[Node], src_version: str,
                      replace: Iterable[str] = ()) -> None:
        """Add ``symbols`` to the library. Symbols named in ``replace`` are removed
        first."""
        lib = self.load_symbols()
        gone = set(replace)
        if gone:
            lib[:] = [c for c in lib if not (head(c) == "symbol" and str(c[1]) in gone)]
        # The file takes the newer of the two versions: the KiCad parser of a given
        # version reads the constructs of earlier versions.
        if src_version > ki.lib_version(lib):
            ki.set_lib_version(lib, src_version)
        lib.extend(symbols)
        self._save_symbols(lib)

    def _save_symbols(self, lib: Node) -> None:
        atomic_write(self.sym_file, dumps(lib))

    def write_footprint(self, fp: Node, name: str) -> Path:
        path = self.fp_dir / f"{name}.kicad_mod"
        atomic_write(path, dumps(fp))
        return path

    def add_model(self, src: Path, name: str, overwrite: bool) -> Path:
        """Copy a 3D model. Returns the final path (reuses an identical file)."""
        dst = self.model_dir / name
        if dst.exists():
            same = filecmp.cmp(src, dst, shallow=False)
            if same or overwrite:
                self._fix_case(dst)
            if same:
                return dst
            if not overwrite:
                dst = free_path(dst)
        tmp = dst.with_name(dst.name + ".kimport-tmp")
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return dst

    def _fix_case(self, path: Path) -> None:
        """On Windows, ``part.step`` is also found under the name ``part.STEP``: write it as
        asked. The footprints that use the old name still find it."""
        names = [p.name for p in path.parent.iterdir()]
        if path.name not in names:
            for name in names:
                if name.lower() == path.name.lower():
                    os.replace(path.with_name(name), path)
                    return

    def remove(self, comp: Component) -> List[str]:
        """Remove a component: symbols (except those a remaining symbol derives from),
        footprints, and the 3D models no other footprint uses."""
        names = comp.symbols or comp.footprints or comp.models
        with self.change("Removal of " + short_list(names)):
            return self._remove(comp)

    def _remove(self, comp: Component) -> List[str]:
        removed: List[str] = []
        if comp.symbols:
            lib = self.load_symbols()
            gone = set(comp.symbols)
            gone -= set(ki.needed_parents(
                {ki.symbol_name(c): ki.symbol_extends(c) for c in ki.top_symbols(lib)}, gone))
            found = [ki.symbol_name(c) for c in ki.top_symbols(lib) if ki.symbol_name(c) in gone]
            if found:
                lib[:] = [c for c in lib if not (head(c) == "symbol" and str(c[1]) in gone)]
                self._save_symbols(lib)
                removed += [f"symbol {self.name}:{s}" for s in found]
        for f in comp.footprints:
            p = self.fp_dir / f"{f}.kicad_mod"
            if p.is_file():
                p.unlink()
                removed.append(f"footprint {self.name}:{f}")
        used = self._models_in_use()
        for m in comp.models:
            p = self.model_dir / m
            if p.is_file() and m.lower() not in used:
                p.unlink()
                removed.append(f"3D model {m}")
        self.log({"action": "remove", "items": comp.to_dict(), "removed": removed})
        return removed

    def _models_in_use(self) -> set:
        """Names (lower case) of the 3D models the remaining footprints refer to."""
        used = set()
        for p in self.fp_dir.glob("*.kicad_mod"):
            try:
                for m in ki.footprint_models(parse_file(p)):
                    used.add(ki.model_basename(m).lower())
            except (OSError, ValueError):
                continue
        return used

    def forget(self, comp: Component) -> None:
        """Stop tracking a component (it leaves the list); its files stay in the
        library."""
        self.log({"action": "forget", "items": comp.to_dict()})

    def _to_relink(self, text: str, only_lost: bool) -> Optional[Path]:
        """The 3D file of the library that this path should lead to, if the path must be written
        again. One that works stays as the user wrote it, except an absolute one."""
        target = self.model_dir / text.replace("\\", "/").rsplit("/", 1)[-1]
        if not target.is_file() or text == self.model_ref(target):
            return None
        keep = only_lost or self.profile.model_path or not os.path.isabs(text)
        return None if keep and self._leads_to(text, target) else target

    def lost_models(self) -> int:
        """Number of footprints that do not find their 3D model, when the library has it."""
        count = 0
        for p in self.fp_dir.glob("*.kicad_mod") if self.fp_dir.is_dir() else ():
            try:
                paths = ki.model_paths(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            count += any(self._to_relink(text, only_lost=True) for text in paths)
        return count

    def relink_models(self) -> int:
        """Rewrite the 3D path of the footprints whose model is in the library, if it does not
        lead there (see :meth:`model_ref`). Returns the number of footprints changed."""
        if not self.fp_dir.is_dir():
            return 0
        count = 0
        for p in sorted(self.fp_dir.glob("*.kicad_mod")):
            try:
                fp = parse_file(p)
            except (OSError, ValueError):
                continue
            changed = False
            for m in ki.footprint_models(fp):
                target = self._to_relink(str(m[1]), only_lost=False)
                if target is not None:
                    m[1] = QStr(self.model_ref(target))
                    changed = True
            if changed:
                self._backup(p)
                atomic_write(p, dumps(fp))
                count += 1
        return count

    def _moves(self, new: "Library") -> List[Tuple[Path, Path]]:
        pairs = zip((*self.paths(), self.history_file), (*new.paths(), new.history_file))
        return [(a, b) for a, b in pairs if a.exists() and norm_path(a) != norm_path(b)]

    def check_relocate(self, new: "Library") -> None:
        """Raise ``FileExistsError`` if :meth:`relocate` would overwrite something."""
        for _, dst in self._moves(new):
            if dst.exists():
                raise FileExistsError(f"{dst} already exists: cannot move")

    def relocate(self, new: "Library", keep: Iterable["Library"] = ()) -> List[str]:
        """Move the files to the layout (or name) of ``new``: symbol file,
        footprints, 3D models, history. The symbols' ``Old:footprint`` links and
        the 3D paths are updated. What a library in ``keep`` also uses is copied."""
        self.check_relocate(new)
        shared = {norm_path(p) for lib in keep for p in lib.paths()}
        done = []
        for src, dst in self._moves(new):
            dst.parent.mkdir(parents=True, exist_ok=True)
            if norm_path(src) not in shared:
                shutil.move(str(src), str(dst))
            elif src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
            done.append(f"{src} -> {dst}")
        if new.name != self.name and new.sym_file.exists():
            lib = new.load_symbols()
            for s in ki.top_symbols(lib):
                fp = ki.get_property(s, "Footprint") or ""
                if fp.startswith(self.name + ":"):
                    ki.set_property(s, "Footprint", new.name + fp[len(self.name):])
            new.begin()
            new._backup(new.sym_file)
            new._save_symbols(lib)
            if new.history_file.exists():  # the history follows the new name
                entries = [dict(e, library=new.name) for e in new._read_history(new.history_file)]
                atomic_write(new.history_file, "".join(
                    json.dumps(e, ensure_ascii=False) + "\n" for e in entries))
        new.relink_models()
        self.versions.copy_to(new.versions)
        return done

    def delete_files(self, keep: Iterable["Library"] = ()) -> List[str]:
        """Take the library's files out of the folder (symbols, footprints, 3D
        models, history, versions), then the folders left empty.

        Nothing is erased: everything is moved to ``.kimport/trash/<date>`` (a
        folder may hold files added by hand). Always kept: a path shared with a
        library in ``keep``, and any path that is or contains the root,
        ``.kimport`` or the project. Returns the paths taken out."""
        protected = [norm_path(p) for lib in keep
                     for p in (*lib.paths(), lib.history_file)]
        root = norm_path(self.root)
        never = [root, norm_path(self.meta_dir)] + ([norm_path(self.project_dir)] if self.project_dir else [])
        trash = self.meta_dir / "trash" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        deleted = []
        records = (self.history_file, self.versions.file)
        for p in (*self.paths(), *records):
            n = norm_path(p)
            if p in records:
                pass  # in .kimport: the only files allowed there
            elif (not is_inside(n, root) or any(is_inside(q, n) for q in never)
                  or is_inside(n, never[1])):
                continue
            if not p.exists() or any(is_inside(n, q) or is_inside(q, n) for q in protected):
                continue
            dst = trash / p.relative_to(self.root)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(dst))
            deleted.append(str(p))
            parent = p.parent  # empty folders of the layout, root included
            while is_inside(norm_path(parent), root) and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
        return deleted

    # ------------------------------------------------------------ history
    def log(self, entry: Dict) -> None:
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        entry = {"date": datetime.now().isoformat(timespec="seconds"), "library": self.name,
                 **entry}
        with open(self.history_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    @staticmethod
    def _read_history(path: Path) -> List[Dict]:
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def history(self) -> List[Dict]:
        """History of this library, including the one from version 0.1 (shared
        ``.kimport/history.jsonl``, filtered on the library name)."""
        legacy = [e for e in self._read_history(self.meta_dir / "history.jsonl")
                  if e.get("library", self.name) == self.name
                  and any(f" {self.name}:" in w for w in e.get("written", []) + e.get("skipped", []))]
        return legacy + self._read_history(self.history_file)


def same_item(a: Node, b: Node) -> bool:
    """Two items are identical, ignoring UUIDs and the date."""
    return _canon(a) == _canon(b)


def _canon(n):
    if isinstance(n, list):
        if head(n) in ("uuid", "tstamp", "tedit", "generator", "generator_version"):
            return None
        return [_canon(x) for x in n if _canon(x) is not None]
    return str(n)
