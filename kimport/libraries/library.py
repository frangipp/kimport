"""The user's local libraries.

A library is described by a :class:`~kimport.libraries.profile.LibraryProfile`: a name, a root
folder and an editable layout (path templates relative to the root, where ``{name}`` is replaced
by the library name). By default::

    <root>/
      <name>.kicad_sym     all the symbols
      <name>.pretty/       one .kicad_mod file per footprint
      <name>3D/            3D models (.step)
      .kimport/            import history and backups

The 3D model paths written in the footprints are relative to the KiCad project
folder (KiCad resolves a relative path from the project folder).

All writes are atomic (temporary file, then rename), and every file that is
changed or removed is first backed up in ``.kimport/backups``.
"""

from __future__ import annotations

import filecmp
import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from kimport.files import atomic_write, free_path, is_inside, norm_path
from kimport.kicad import items as ki
from kimport.kicad.env import config_dir
from kimport.kicad.sexpr import Node, QStr, dumps, head, parse_file
from kimport.kicad.tables import PIN_KEYS, SCOPES, TABLE_DESCR, TABLES, LibTable, set_pinned
from kimport.libraries.profile import LibraryProfile, display_path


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


class Library:
    def __init__(self, profile: LibraryProfile, project_dir: Optional[Path] = None):
        self.profile = profile
        self.root = Path(profile.root).expanduser()
        self.name = profile.name
        self.project_dir = Path(project_dir).expanduser() if project_dir else None
        self._backup_dir: Optional[Path] = None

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

    @property
    def meta_dir(self) -> Path:
        return self.root / ".kimport"

    @property
    def history_file(self) -> Path:
        return self.meta_dir / f"{self.name}.history.jsonl"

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

    def model_ref(self, p: Path) -> str:
        """3D model path as written in the footprint: relative to the project when
        possible, otherwise absolute."""
        return self.project_relative(p) or Path(os.path.abspath(p)).as_posix()

    def table_uri(self, p: Path, scope: str) -> str:
        """URI for a library table. The project table uses ``${KIPRJMOD}`` (the
        project folder), the global table an absolute path."""
        if scope == "project":
            rel = self.project_relative(p)
            if rel is not None:
                return "${KIPRJMOD}" if rel == "." else "${KIPRJMOD}/" + rel
        return Path(os.path.abspath(p)).as_posix()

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

    # ------------------------------------------------------------ backups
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
        """Start a transaction (one backup folder per operation)."""
        self._backup_dir = None
        self.ensure()

    @property
    def last_backup_dir(self) -> Optional[Path]:
        return self._backup_dir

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
        self._backup(self.sym_file)
        atomic_write(self.sym_file, dumps(lib))

    def write_footprint(self, fp: Node, name: str) -> Path:
        path = self.fp_dir / f"{name}.kicad_mod"
        self._backup(path)
        atomic_write(path, dumps(fp))
        return path

    def add_model(self, src: Path, name: str, overwrite: bool) -> Path:
        """Copy a 3D model. Returns the final path (reuses an identical file)."""
        dst = self.model_dir / name
        if dst.exists():
            if filecmp.cmp(src, dst, shallow=False):
                return dst
            if overwrite:
                self._backup(dst)
            else:
                dst = free_path(dst)
        tmp = dst.with_name(dst.name + ".kimport-tmp")
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return dst

    def remove(self, comp: Component) -> List[str]:
        """Remove a component: symbols (except those a remaining symbol derives from),
        footprints, and the 3D models no other footprint uses. Everything is backed up
        before removal."""
        self.begin()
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
                self._backup(p)
                p.unlink()
                removed.append(f"footprint {self.name}:{f}")
        used = self._models_in_use()
        for m in comp.models:
            p = self.model_dir / m
            if p.is_file() and m.lower() not in used:
                self._backup(p)
                p.unlink()
                removed.append(f"3D model {m}")
        self.log({"action": "remove", "items": comp.to_dict(), "removed": removed,
                  "backup": str(self._backup_dir) if self._backup_dir else None})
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

    def relink_models(self) -> int:
        """Rewrite the 3D path of the footprints whose model is in the library
        (path relative to the project). Returns the number of footprints
        changed."""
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
                target = self.model_dir / ki.model_basename(m)
                if target.is_file() and str(m[1]) != self.model_ref(target):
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
            new._save_symbols(lib)
            if new.history_file.exists():  # the history follows the new name
                entries = [dict(e, library=new.name) for e in new._read_history(new.history_file)]
                atomic_write(new.history_file, "".join(
                    json.dumps(e, ensure_ascii=False) + "\n" for e in entries))
        new.relink_models()
        return done

    def delete_files(self, keep: Iterable["Library"] = ()) -> List[str]:
        """Take the library's files out of the folder (symbols, footprints, 3D
        models, history), then the folders left empty.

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
        for p in (*self.paths(), self.history_file):
            n = norm_path(p)
            if p == self.history_file:
                pass  # the history is in .kimport: the only file allowed there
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

    # ------------------------------------------------------------ KiCad tables
    def table_dir(self, scope: str) -> Path:
        if scope == "global":
            return config_dir()
        if self.project_dir is None:
            raise ValueError("no project folder configured: cannot add to the project tables")
        return self.project_dir

    def register(self, scope: Optional[str] = None, table_dir: Optional[Path] = None,
                 favorite: Optional[bool] = None) -> Dict[str, str]:
        """Register the library in the project tables or in KiCad's global tables
        (by default: the profile's settings), and pin it as a favourite (or unpin
        it) according to ``favorite``.

        Returns {file: "added" | "updated" | "already present", "favorite": ...}.
        KiCad must reload the project (or be restarted for the global table).
        """
        scope = scope or self.profile.scope
        favorite = self.profile.favorite if favorite is None else favorite
        if scope not in SCOPES:
            raise ValueError(f"unknown scope: {scope}")
        table_dir = table_dir or self.table_dir(scope)
        self.ensure()
        result = {}
        for (fname, root_name), target in zip(TABLES, (self.sym_file, self.fp_dir)):
            table = LibTable(table_dir / fname, root_name, create=(scope == "project"))
            result[fname] = table.add(self.name, self.table_uri(target, scope), TABLE_DESCR)
        settings = self.settings_file(scope)
        if settings is not None:
            changed = set_pinned(settings, scope, self.name, favorite)
            result["favorite"] = ("added" if favorite else "removed") if changed else \
                ("already present" if favorite else "no")
        return result

    def sync_kicad(self) -> Dict[str, str]:
        """Apply the profile's integration settings: registration in the right
        table (and removal from the other one), favourite. Returns the changes."""
        out: Dict[str, str] = {}
        keep = self.profile.scope if self.profile.kicad else None
        for scope in SCOPES:
            if scope == keep:
                continue
            try:
                if self.unregister(scope):
                    out[f"{scope} tables"] = "removed"
            except (OSError, ValueError):
                pass
        if keep:
            out.update(self.register())
        return out

    def settings_file(self, scope: str) -> Optional[Path]:
        """File where KiCad stores the favourites: the project's .kicad_pro, or
        kicad_common.json for the global tables (None if it does not exist)."""
        if scope == "global":
            f = config_dir() / "kicad_common.json"
            return f if f.is_file() else None
        if self.project_dir is None:
            return None
        pros = sorted(self.project_dir.glob("*.kicad_pro"))
        same = [p for p in pros if p.stem == self.project_dir.name]
        return (same or pros or [None])[0]

    def is_registered(self) -> bool:
        """Is the library in KiCad the way the profile asks (right table, right
        address, favourite)?"""
        scope = self.profile.scope
        try:
            table_dir = self.table_dir(scope)
            if not all(LibTable(table_dir / fname, root).uri(self.name) == self.table_uri(target, scope)
                       for (fname, root), target in zip(TABLES, (self.sym_file, self.fp_dir))):
                return False
            settings = self.settings_file(scope)
            if settings is None:
                return True
            section, sym_key, fp_key = PIN_KEYS[scope]
            sec = json.loads(settings.read_text(encoding="utf-8")).get(section, {})
            pinned = all(self.name in sec.get(k, []) for k in (sym_key, fp_key))
            return pinned == self.profile.favorite
        except (OSError, ValueError):
            return False

    def unregister(self, scope: str = "project", table_dir: Optional[Path] = None,
                   name: Optional[str] = None) -> bool:
        """Remove an entry created by kimport (and its favourite). Returns True if a
        table was changed."""
        table_dir = table_dir or self.table_dir(scope)
        changed = False
        for fname, root_name in TABLES:
            path = table_dir / fname
            if path.exists():
                changed |= LibTable(path, root_name).remove(name or self.name, only_kimport=True)
        settings = self.settings_file(scope)
        if settings is not None:
            set_pinned(settings, scope, name or self.name, pinned=False)
        return changed


def same_item(a: Node, b: Node) -> bool:
    """Two items are identical, ignoring UUIDs and the date."""
    return _canon(a) == _canon(b)


def _canon(n):
    if isinstance(n, list):
        if head(n) in ("uuid", "tstamp", "tedit", "generator", "generator_version"):
            return None
        return [_canon(x) for x in n if _canon(x) is not None]
    return str(n)
