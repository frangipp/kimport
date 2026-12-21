"""The user's local libraries.

A library is described by a :class:`LibraryProfile`: a name, a root folder and an
editable layout (path templates relative to the root, where ``{name}`` is replaced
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
import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Optional

from . import kicad_items as ki
from .kicad_env import config_dir
from .sexpr import Node, QStr, dumps, find_all, get_value, head, parse_file

DEFAULT_LAYOUT = {
    "symbols": "{name}.kicad_sym",
    "footprints": "{name}.pretty",
    "models": "{name}3D",
}

SCOPES = ("project", "global")
TABLES = (("sym-lib-table", "sym_lib_table"), ("fp-lib-table", "fp_lib_table"))
TABLE_DESCR = "Personal library (kimport)"  # "(kimport)" identifies our entries
# Favourite libraries (pinned at the top of the lists in the KiCad editors):
# in the .kicad_pro for the project, in kicad_common.json for the global tables.
PIN_KEYS = {"project": ("libraries", "pinned_symbol_libs", "pinned_footprint_libs"),
            "global": ("session", "pinned_symbol_libs", "pinned_fp_libs")}


def clean_library_name(name: str) -> str:
    """The one name of a library: in the settings, in KiCad (tables and
    ``Name:footprint`` links), in the file names and in the history. Characters KiCad
    does not accept, spaces included, become ``_``. An empty name stays empty
    (reported by :meth:`LibraryProfile.problems`)."""
    return ki.sanitize_name(name) if name.strip() else ""


@dataclass
class LibraryProfile:
    """Settings of one library (serialised in config.json). To change the name, build a
    new profile (``dataclasses.replace``): it is cleaned at construction."""
    name: str = "MyLib"
    root: str = ""
    symbols: str = DEFAULT_LAYOUT["symbols"]
    footprints: str = DEFAULT_LAYOUT["footprints"]
    models: str = DEFAULT_LAYOUT["models"]
    # KiCad integration: registered or not, in the project (local) or global
    # table, and pinned as a favourite.
    kicad: bool = True
    scope: str = "project"
    favorite: bool = True

    def __post_init__(self):
        self.name = clean_library_name(self.name)

    def layout(self) -> Dict[str, str]:
        """Paths relative to the root, with ``{name}`` replaced."""
        return {k: getattr(self, k).replace("{name}", self.name).strip().replace("\\", "/")
                for k in DEFAULT_LAYOUT}

    def problems(self) -> List[str]:
        """Configuration errors (empty list when everything is fine)."""
        out = []
        if self.scope not in SCOPES:
            out.append(f"unknown scope: {self.scope}")
        if not self.name:
            out.append("the library name is empty")
        if not self.root.strip():
            out.append("no library folder selected")
        lay = self.layout()
        for key, label in (("symbols", "symbol file"), ("footprints", "footprint folder"),
                           ("models", "3D model folder")):
            p = PurePosixPath(lay[key])
            if (not p.parts or p.is_absolute() or ":" in lay[key] or ".." in p.parts
                    or "." in lay[key].split("/")):
                out.append(f"{label}: a path relative to the root folder is expected "
                           f"(not \".\", \"..\" or the root itself)")
            elif p.parts[0].lower() == ".kimport":
                out.append(f"{label}: the .kimport folder is reserved for kimport")
        if not lay["symbols"].endswith(".kicad_sym"):
            out.append("the symbol file must end with .kicad_sym")
        if not lay["footprints"].endswith(".pretty"):
            out.append("the footprint folder must end with .pretty")
        paths = [PurePosixPath(v.lower()) for v in lay.values()]
        if len(set(paths)) < 3:
            out.append("symbols, footprints and 3D models need distinct paths")
        elif any(a != b and a in b.parents for a in paths for b in paths):
            out.append("a path cannot be inside another one "
                       "(symbols, footprints, 3D models)")
        return out


PROJECT_VAR = "${KIPRJMOD}"  # KiCad variable: folder of the open project


def display_path(p, project_dir: Optional[Path] = None) -> str:
    """Path shown to the user: relative to the project with KiCad's
    ``${KIPRJMOD}`` variable when possible (only the project path stays absolute)."""
    if not p:
        return ""
    absolute = Path(os.path.abspath(Path(p).expanduser()))
    if project_dir:
        try:
            rel = os.path.relpath(absolute, os.path.abspath(project_dir))
        except ValueError:  # Windows: different drives
            return absolute.as_posix()
        rel = Path(rel).as_posix()
        return PROJECT_VAR if rel == "." else f"{PROJECT_VAR}/{rel}"
    return absolute.as_posix()


def expand_path(text: str, project_dir: Optional[Path] = None) -> str:
    """Inverse of display_path: replaces ``${KIPRJMOD}`` with the project folder."""
    text = text.strip()
    if text.startswith(PROJECT_VAR) and project_dir:
        rest = text[len(PROJECT_VAR):].lstrip("/\\")
        return os.path.normpath(os.path.join(os.path.abspath(project_dir), rest))
    return text


def layout_tree(profile: LibraryProfile, project_dir: Optional[Path] = None) -> List[str]:
    """Layout the profile will produce, as text, folders then files, in
    alphabetical order:

        ${KIPRJMOD}/../Libraries/
        ├── .kimport/
        ├── MyLib.pretty/
        ├── MyLib3D/
        └── MyLib.kicad_sym
    """
    lay = profile.layout()
    tree: Dict[str, dict] = {}
    for rel, is_dir in ((lay["symbols"], False), (lay["footprints"], True),
                        (lay["models"], True), (".kimport", True)):
        parts = [p for p in rel.split("/") if p]
        node = tree
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            node = node.setdefault(part + ("/" if (is_dir or not last) else ""), {})
    root = display_path(profile.root, project_dir).rstrip("/") if profile.root else "<root folder>"
    lines = [root + "/"]

    def walk(node: Dict[str, dict], prefix: str) -> None:
        # Like the Windows file explorer: folders first, then files, each in
        # alphabetical order.
        keys = sorted(node, key=lambda k: (not k.endswith("/"), k.lower()))
        for i, key in enumerate(keys):
            last = i == len(keys) - 1
            lines.append(prefix + ("└── " if last else "├── ") + key)
            walk(node[key], prefix + ("    " if last else "│   "))

    walk(tree, "")
    return lines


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

    def describe(self, lib_name: str) -> List[str]:
        return ([f"symbol {lib_name}:{s}" for s in self.symbols]
                + [f"footprint {lib_name}:{f}" for f in self.footprints]
                + [f"3D model {m}" for m in self.models])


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
            _atomic_write(self.sym_file, dumps(ki.new_symbol_lib()))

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
        _atomic_write(self.sym_file, dumps(lib))

    def write_footprint(self, fp: Node, name: str) -> Path:
        path = self.fp_dir / f"{name}.kicad_mod"
        self._backup(path)
        _atomic_write(path, dumps(fp))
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
                dst = _free_name(dst)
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
                _atomic_write(p, dumps(fp))
                count += 1
        return count

    def relocate(self, new: "Library") -> List[str]:
        """Move the files to the layout (or name) of ``new``: symbol file,
        footprints, 3D models, history. The symbols' ``Old:footprint`` links and
        the 3D paths are updated."""
        moves = [(self.sym_file, new.sym_file), (self.fp_dir, new.fp_dir),
                 (self.model_dir, new.model_dir), (self.history_file, new.history_file)]
        for src, dst in moves:
            if src.exists() and dst.exists() and _norm(src) != _norm(dst):
                raise FileExistsError(f"{dst} already exists: cannot move")
        done = []
        for src, dst in moves:
            if src.exists() and _norm(src) != _norm(dst):
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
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
                _atomic_write(new.history_file, "".join(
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
        protected = [_norm(p) for lib in keep
                     for p in (lib.sym_file, lib.fp_dir, lib.model_dir, lib.history_file)]
        root = _norm(self.root)
        never = [root, _norm(self.meta_dir)] + ([_norm(self.project_dir)] if self.project_dir else [])
        trash = self.meta_dir / "trash" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        deleted = []
        for p in (self.sym_file, self.fp_dir, self.model_dir, self.history_file):
            n = _norm(p)
            if p == self.history_file:
                pass  # the history is in .kimport: the only file allowed there
            elif (not _inside(n, root) or any(_inside(q, n) for q in never)
                  or _inside(n, never[1])):
                continue
            if not p.exists() or any(_inside(n, q) or _inside(q, n) for q in protected):
                continue
            dst = trash / p.relative_to(self.root)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(dst))
            deleted.append(str(p))
            parent = p.parent  # empty folders of the layout, root included
            while _inside(_norm(parent), root) and parent.is_dir() and not any(parent.iterdir()):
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
        _atomic_write(self.path, _dump_table(table))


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
        _atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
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


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".kimport-tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def _norm(p: Path) -> str:
    return os.path.normcase(os.path.abspath(p))


def _inside(child: str, parent: str) -> bool:
    """``child`` (normalised) is ``parent`` or lies inside it."""
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def _free_name(p: Path) -> Path:
    i = 1
    while True:
        cand = p.with_name(f"{p.stem}_{i}{p.suffix}")
        if not cand.exists():
            return cand
        i += 1


def file_sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def same_item(a: Node, b: Node) -> bool:
    """Two items are identical, ignoring UUIDs and the date."""
    return _canon(a) == _canon(b)


def _canon(n):
    if isinstance(n, list):
        if head(n) in ("uuid", "tstamp", "tedit", "generator", "generator_version"):
            return None
        return [_canon(x) for x in n if _canon(x) is not None]
    return str(n)
