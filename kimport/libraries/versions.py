"""Versions of a library: what it held after each change, a little like git.

Everything is in ``.kimport/versions``::

    <library>.jsonl      one line per version: its date, its text, what is new and what has gone
    <library>.index      content of the files the last time, so as not to read them all again
    objects/ab/cdef…     the contents, compressed. The same content is there only once

A version is a *tree*: the content of each symbol, footprint and 3D model, under its name. A
symbol is kept alone, not with its file: a file of 300 symbols is not copied at each change.

What depends on the library or on the project is not part of a content: the name of the library
in the link of a symbol to its footprint, and the path of a 3D model of the library. So a library
that is renamed or moved keeps its versions, and what comes back from one fits its new place.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from kimport.files import atomic_write
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node, QStr, dumps, parse

if TYPE_CHECKING:
    from kimport.libraries.library import Library

SYMBOL, FOOTPRINT, MODEL = KINDS = ("symbol", "footprint", "model")
Key = Tuple[str, str]                          # kind and name of an item
Tree = Dict[Key, str]                          # item -> its content (name of the object)

# Why a version was made.
START = "start"          # what the library held when its history began
APPLY = "apply"          # a change made by kimport
OUTSIDE = "outside"      # a change found by kimport: KiCad, another program, a copy of files
START_TEXT = "Start of the history"
OUTSIDE_TEXT = "Changes made outside kimport"

NAME, MODELS = "{name}:", "{models}/"          # stand for the library in the contents
# A file changed again so soon could have the same date: its content is read again (seconds).
SAME_DATE = 2


class Difference(NamedTuple):
    kind: str
    name: str
    before: Optional[str]                      # None: not there
    after: Optional[str]


def differences(before: Tree, after: Tree) -> List[Difference]:
    keys = [k for k in {**before, **after} if before.get(k) != after.get(k)]
    keys.sort(key=lambda k: (k[1].lower(), KINDS.index(k[0])))
    return [Difference(*k, before.get(k), after.get(k)) for k in keys]


@dataclass(eq=False)
class Version:
    number: int                                # 0: what the library holds now, not kept yet
    date: str
    kind: str
    text: str
    tree: Tree
    before: Optional[Tree] = None              # the version before; None for the first one
    before_number: int = 0
    symbol_format: str = ki.DEFAULT_SYMBOL_LIB_VERSION
    _changes: Optional[List[Difference]] = field(default=None, repr=False)

    @property
    def changes(self) -> List[Difference]:
        if self._changes is None:
            self._changes = [] if self.before is None else differences(self.before, self.tree)
        return self._changes


class Versions:
    def __init__(self, lib: "Library"):
        self.lib = lib
        self.folder = lib.meta_dir / "versions"
        self.objects = self.folder / "objects"
        self.file = self.folder / f"{lib.name}.jsonl"
        self.index_file = self.folder / f"{lib.name}.index"

    # ------------------------------------------------------------ contents
    def _object(self, name: str) -> Path:
        return self.objects / name[:2] / name[2:]

    def _keep(self, data: bytes, store: bool) -> str:
        """Name of a content, written if it is not there yet."""
        name = hashlib.sha256(data).hexdigest()
        path = self._object(name)
        if store and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".kimport-tmp")
            tmp.write_bytes(zlib.compress(data, 6))
            os.replace(tmp, path)
        return name

    def read(self, name: str) -> bytes:
        try:
            data = zlib.decompress(self._object(name).read_bytes())
        except zlib.error:
            data = b""
        if hashlib.sha256(data).hexdigest() != name:
            raise ValueError("a content of the history is damaged")
        return data

    def node(self, kind: str, name: str) -> Node:
        """A symbol or a footprint, for this library as it is now."""
        node = parse(self.read(name).decode("utf-8"))
        if kind == SYMBOL:
            link = ki.get_property(node, "Footprint") or ""
            if link.startswith(NAME):
                ki.set_property(node, "Footprint", f"{self.lib.name}:{link[len(NAME):]}")
        else:
            for m in ki.footprint_models(node):
                if str(m[1]).startswith(MODELS):
                    m[1] = QStr(self.lib.model_ref(self.lib.model_dir / str(m[1])[len(MODELS):]))
        return node

    def symbol_content(self, node: Node) -> bytes:
        link = ki.get_property(node, "Footprint") or ""
        if link.startswith(self.lib.name + ":"):
            node = [list(c) if isinstance(c, list) else c for c in node]
            ki.set_property(node, "Footprint", NAME + link[len(self.lib.name) + 1:])
        return dumps(node).encode("utf-8")

    def footprint_content(self, data: bytes, moved: bool = False) -> bytes:
        """``moved``: the 3D models of the library may have been somewhere else."""
        try:
            node = parse(data.decode("utf-8"))
            for m in ki.footprint_models(node):
                name, path = ki.model_basename(m), str(m[1]).replace("\\", "/")
                if path == self.lib.model_ref(self.lib.model_dir / name) or (
                        moved and "${KICAD" not in path
                        and path.split("/")[-2:-1] == [self.lib.model_dir.name]):
                    m[1] = QStr(MODELS + name)
            return dumps(node).encode("utf-8")
        except ValueError:                     # damaged: kept as it is
            return data

    # ------------------------------------------------------------ what the library holds
    def now(self, store: bool = False) -> Tree:
        """What the library holds on the disk. ``store``: keep the contents too."""
        lib, tree = self.lib, {}
        place = [lib.name, lib.model_ref(lib.model_dir)]     # what the contents depend on
        old = self._index(place)
        files, index = {}, {"place": place, "files": {}, "time": time.time()}
        if lib.sym_file.is_file():
            files[SYMBOL, ""] = lib.sym_file
        if lib.fp_dir.is_dir():
            files.update(((FOOTPRINT, p.stem), p) for p in lib.fp_dir.glob("*.kicad_mod"))
        if lib.model_dir.is_dir():
            files.update(((MODEL, p.name), p) for p in lib.model_dir.iterdir()
                         if p.is_file() and not p.name.endswith(".kimport-tmp"))
        for (kind, name), path in files.items():
            stat, key = path.stat(), f"{kind}/{name}"
            seen = old["files"].get(key)
            fresh = (seen is not None and seen[:2] == [stat.st_size, stat.st_mtime_ns]
                     and stat.st_mtime < old["time"] - SAME_DATE)
            content = seen[2] if fresh else None
            if fresh and store and not all(self._object(x).exists() for x in (
                    content.values() if kind == SYMBOL else [content])):
                content = None
            if content is None:
                data = path.read_bytes()
                if kind == SYMBOL:
                    content = self.symbols(parse(data.decode("utf-8")), store)
                else:
                    content = self._keep(self.footprint_content(data) if kind == FOOTPRINT
                                         else data, store)
            index["files"][key] = [stat.st_size, stat.st_mtime_ns, content]
            if kind == SYMBOL:
                tree.update(((SYMBOL, n), x) for n, x in content.items())
            else:
                tree[kind, name] = content
        if store:
            atomic_write(self.index_file, json.dumps(index))
        return tree

    def stamp(self) -> List[Tuple[str, int, int]]:
        """Name, size and date of each file of the library: another stamp, another content."""
        sym_file, *folders = self.lib.paths()
        files = [sym_file] if sym_file.is_file() else []
        for folder in folders:
            files += [p for p in folder.iterdir() if p.is_file()] if folder.is_dir() else []
        return sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in files)

    def symbols(self, lib: Node, store: bool) -> Dict[str, str]:
        return {ki.symbol_name(s): self._keep(self.symbol_content(s), store)
                for s in ki.top_symbols(lib)}

    def _index(self, place: list) -> Dict[str, Any]:
        try:
            index = json.loads(self.index_file.read_text(encoding="utf-8"))
            if index["place"] == place:
                return index
        except (OSError, ValueError, KeyError):
            pass
        return {"files": {}, "time": 0}

    # ------------------------------------------------------------ versions
    def exist(self) -> bool:
        return self.file.exists()

    def all(self) -> List[Version]:
        """Oldest first."""
        out: List[Version] = []
        if not self.file.exists():
            return out
        for line in self.file.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:                 # cut by a power failure: the next one has it all
                continue
            tree = dict(out[-1].tree) if out else {}
            for kind, names in e["gone"].items():
                for name in names:
                    tree.pop((kind, name), None)
            for kind, items in e["new"].items():
                tree.update(((kind, name), x) for name, x in items.items())
            out.append(Version(e["version"], e["date"], e["kind"], e["text"], tree,
                               out[-1].tree if out else None, out[-1].number if out else 0,
                               e["format"]))
        return out

    @staticmethod
    def _line(v: Version) -> str:
        new: Dict[str, Dict[str, str]] = {}
        gone: Dict[str, List[str]] = {}
        for d in differences(v.before or {}, v.tree):
            if d.after is None:
                gone.setdefault(d.kind, []).append(d.name)
            else:
                new.setdefault(d.kind, {})[d.name] = d.after
        return json.dumps({"version": v.number, "date": v.date, "kind": v.kind, "text": v.text,
                           "format": v.symbol_format, "new": new, "gone": gone},
                          ensure_ascii=False) + "\n"

    def _write(self, versions: Iterable[Version]) -> None:
        atomic_write(self.file, "".join(map(self._line, versions)))

    def keep_outside(self) -> Optional[Version]:
        """Keep what was changed outside kimport as a version, and begin the history if there is
        none. Not if the library is not there: its drive may be off."""
        if not self.lib.sym_file.is_file():
            return None
        return self.save(OUTSIDE, OUTSIDE_TEXT)

    def save(self, kind: str, text: str) -> Optional[Version]:
        """Keep what the library holds now as a new version. None if nothing has changed."""
        versions = self.all() or self.start()
        last, tree = versions[-1], self.now(store=True)
        if tree == last.tree:
            return None
        new = Version(last.number + 1, _date(), kind, text, tree, last.tree, last.number,
                      self._symbol_format())
        # One line more. The end of a line that was cut must not spoil this one.
        whole = self.file.read_bytes().endswith(b"\n")
        with open(self.file, "a", encoding="utf-8", newline="\n") as f:
            f.write(("" if whole else "\n") + self._line(new))
        return new

    def start(self) -> List[Version]:
        """Begin the history, with what the backups of the former versions of kimport tell."""
        from kimport.libraries.backups import read_backups
        tree, form = self.now(store=True), self._symbol_format()
        out: List[Version] = []
        for date, text, state in read_backups(self, tree):
            if out and state == out[-1].tree:
                continue
            before = out[-1] if out else None
            out.append(Version(len(out) + 1, date, APPLY if before else START,
                               text if before else START_TEXT, state,
                               before.tree if before else None,
                               before.number if before else 0, form))
        if not out:
            out.append(Version(1, _date(), START, START_TEXT, tree, symbol_format=form))
        self._write(out)
        return out

    def _symbol_format(self) -> str:
        return ki.lib_version(self.lib.load_symbols())

    def current(self) -> Optional[Version]:
        """What has changed since the last version, as a version of its own. None if nothing
        has."""
        versions = self.all()
        tree = self.now()
        if not versions or tree == versions[-1].tree:
            return None
        last = versions[-1]
        return Version(0, "", OUTSIDE, OUTSIDE_TEXT, tree, last.tree, last.number,
                       self._symbol_format())

    def removed_outside(self) -> Dict[Key, Tuple[str, bool]]:
        """The items that went away outside kimport and did not come back: their last content,
        and if kimport has changed nothing in the library since."""
        gone: Dict[Key, Tuple[str, str, int]] = {}
        versions, last = self.all(), self.current()
        applied = 0
        for i, v in enumerate(versions + ([last] if last else [])):
            if v.kind == APPLY:
                applied = i
            for d in v.changes:
                if d.after is None:
                    gone[d.kind, d.name] = (d.before or "", v.kind, i)
                else:
                    gone.pop((d.kind, d.name), None)
        return {k: (content, i > applied) for k, (content, kind, i) in gone.items()
                if kind == OUTSIDE}

    # ------------------------------------------------------------ room on the disk
    def size(self) -> int:
        """Bytes taken by the contents of this library. Another one of the same folder may use
        some of them too."""
        names = {x for v in self.all() for x in v.tree.values()}
        return sum(p.stat().st_size for p in map(self._object, names) if p.is_file())

    def forget_before(self, number: int) -> None:
        """Delete the versions older than ``number``, and the contents only they had."""
        versions = [v for v in self.all() if v.number >= number]
        if not versions or versions[0].number != number:
            raise ValueError(f"no version {number}")
        versions[0].before = None
        self._write(versions)
        self.clean()

    def clean(self) -> None:
        """Delete the contents that no version needs, in any library of the folder (or in the
        trash)."""
        used = set()
        for file in self.lib.meta_dir.rglob("*.jsonl"):
            if not file.name.endswith(".history.jsonl") and file.name != "history.jsonl":
                used.update(re.findall(r'"([0-9a-f]{64})"', file.read_text(encoding="utf-8")))
        for p in self.objects.glob("*/*"):
            if p.parent.name + p.name not in used:
                p.unlink()

    def copy_to(self, new: "Versions") -> None:
        """The library has moved: its versions follow. The contents are copied if its folder is
        another one."""
        if not self.file.exists() or new.file == self.file:
            return
        versions = self.all()
        if new.objects != self.objects:
            for name in {x for v in versions for x in v.tree.values()}:
                src, dst = self._object(name), new._object(name)
                if src.exists() and not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dst.with_name(dst.name + ".kimport-tmp")
                    tmp.write_bytes(src.read_bytes())
                    os.replace(tmp, dst)
        new._write(versions)
        self.file.unlink()
        if self.index_file.exists():
            self.index_file.unlink()


def _date() -> str:
    return datetime.now().isoformat(timespec="seconds")
