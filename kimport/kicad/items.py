"""Edits KiCad symbols and footprints at the S-expression tree level.

These functions only touch names, properties, and the path and position of 3D models: pads,
pins and drawings are never changed here (see the ``standard`` folder for the drawings).
"""

from __future__ import annotations

import re
from typing import Callable, Dict, Iterable, List, Optional

from kimport.kicad.sexpr import Node, QStr, find, find_all, head

DEFAULT_SYMBOL_LIB_VERSION = "20241209"   # KiCad 9 format, readable by KiCad 10
GENERATOR = "kimport"

_BAD_NAME_CHARS = re.compile(r'[:/\\<>|"?*\x00-\x1f]')


def sanitize_name(name: str) -> str:
    """Name usable as a symbol, footprint and file name."""
    name = _BAD_NAME_CHARS.sub("_", name.strip())
    name = re.sub(r"\s+", "_", name)
    return name or "unnamed"


# --------------------------------------------------------------------------
# Symbol libraries
# --------------------------------------------------------------------------

def new_symbol_lib(version: str = DEFAULT_SYMBOL_LIB_VERSION) -> Node:
    return ["kicad_symbol_lib", ["version", version], ["generator", QStr(GENERATOR)]]


def lib_version(lib: Node) -> str:
    v = find(lib, "version")
    return str(v[1]) if v and len(v) > 1 else "0"


def lib_version_at_least(version: str, wanted: int) -> bool:
    return version.isdigit() and int(version) >= wanted


def set_lib_version(lib: Node, version: str) -> None:
    v = find(lib, "version")
    if v is None:
        lib.insert(1, ["version", version])
    else:
        v[1] = version


def top_symbols(lib: Node) -> List[Node]:
    if head(lib) != "kicad_symbol_lib":
        raise ValueError("not a KiCad symbol library")
    return find_all(lib, "symbol")


def symbol_name(sym: Node) -> str:
    return str(sym[1])


def symbol_extends(sym: Node) -> Optional[str]:
    e = find(sym, "extends")
    return str(e[1]) if e and len(e) > 1 else None


def needed_parents(extends: Dict[str, Optional[str]], removed: Iterable[str]) -> Dict[str, List[str]]:
    """Symbols of ``removed`` that must stay, each with the symbols deriving from it.
    KiCad refuses to load a whole library when the parent of one symbol is missing.
    ``extends``: parent (or None) of every symbol of the library."""
    gone, kept = set(removed), {}
    while True:  # a parent that stays keeps its own parent
        users: Dict[str, List[str]] = {}
        for name, parent in extends.items():
            if parent in gone and name not in gone:
                users.setdefault(parent, []).append(name)
        if not users:
            return kept
        kept.update(users)
        gone -= set(users)


def rename_symbol(sym: Node, new: str) -> None:
    """Rename a symbol and its internal units (``NAME_u_s``)."""
    old = symbol_name(sym)
    sym[1] = QStr(new)
    for unit in find_all(sym, "symbol"):
        uname = str(unit[1])
        if uname.startswith(old + "_"):
            unit[1] = QStr(new + uname[len(old):])


def set_extends(sym: Node, parent: str) -> None:
    e = find(sym, "extends")
    if e is not None:
        e[1] = QStr(parent)


def standalone_symbol(name: str, read: Callable[[str], Node], below: tuple = ()) -> Node:
    """A symbol that needs no other one: if it derives from a parent, it takes its drawing.
    ``read`` gives the tree of a symbol, which may be changed here, or raises KeyError."""
    if name in below:
        raise KeyError(name)                       # derives from itself: a broken file
    node = read(name)
    parent = symbol_extends(node)
    if parent is None:
        return node
    whole = standalone_symbol(parent, read, (*below, name))
    rename_symbol(whole, name)
    for prop in find_all(node, "property"):
        old = next((p for p in find_all(whole, "property") if p[1] == prop[1]), None)
        if old is not None:
            if len(prop) > 2 and str(prop[2]):     # an empty field keeps the value of the parent
                old[:] = prop
        else:
            last = max((i for i, c in enumerate(whole) if head(c) == "property"), default=1)
            whole.insert(last + 1, prop)
    return whole


def properties(item: Node) -> Dict[str, str]:
    return {str(p[1]): str(p[2]) for p in find_all(item, "property") if len(p) > 2}


def get_property(item: Node, key: str) -> Optional[str]:
    for p in find_all(item, "property"):
        if len(p) > 2 and str(p[1]) == key:
            return str(p[2])
    return None


def set_property(item: Node, key: str, value: str, hidden: bool = True) -> None:
    for p in find_all(item, "property"):
        if len(p) > 2 and str(p[1]) == key:
            p[2] = QStr(value)
            return
    # Inserted after the last existing property.
    idx = max((i for i, c in enumerate(item) if head(c) == "property"), default=1) + 1
    node: Node = ["property", QStr(key), QStr(value), ["at", "0", "0", "0"],
                  ["effects", ["font", ["size", "1.27", "1.27"]]]]
    if hidden:
        node[-1].append(["hide", "yes"])
    item.insert(idx, node)


# --------------------------------------------------------------------------
# Footprints
# --------------------------------------------------------------------------

def footprint_name(fp: Node) -> str:
    if head(fp) not in ("footprint", "module"):
        raise ValueError("not a KiCad footprint")
    return str(fp[1])


def rename_footprint(fp: Node, new: str) -> None:
    fp[1] = QStr(new)


def footprint_models(fp: Node) -> List[Node]:
    return find_all(fp, "model")


def set_model(fp: Node, path: str) -> None:
    """Point the first 3D model to ``path`` (keeping offset/rotation), or add a
    model if there is none. Any further models are removed."""
    models = footprint_models(fp)
    if models:
        models[0][1] = QStr(path)
        for extra in models[1:]:
            fp.remove(extra)
    else:
        fp.append(["model", QStr(path),
                   ["offset", ["xyz", "0", "0", "0"]],
                   ["scale", ["xyz", "1", "1", "1"]],
                   ["rotate", ["xyz", "0", "0", "0"]]])


def place_model(fp: Node, file_name: str, offset: Iterable[float],
                rotate: Iterable[float]) -> None:
    """Set the position (mm) and the angles (degrees) of the first 3D model. A model is
    added, under ``file_name``, if the footprint has none."""
    if not footprint_models(fp):
        set_model(fp, file_name)
    model = footprint_models(fp)[0]
    model[:] = [c for c in model if head(c) not in ("at", "offset", "rotate")]
    scale = next((i for i, c in enumerate(model) if head(c) == "scale"), len(model))
    model.insert(scale, ["offset", ["xyz", *(f"{v:g}" for v in offset)]])
    model.append(["rotate", ["xyz", *(f"{v:g}" for v in rotate)]])


def is_scaled(fp: Node) -> bool:
    """The first 3D model has another scale than 1."""
    scale = [find(find(m, "scale") or [], "xyz") for m in footprint_models(fp)[:1]]
    return any(xyz and any(float(v) != 1 for v in xyz[1:]) for xyz in scale)


def scale_model(fp: Node, file_name: str, scale: float) -> None:
    """Set the scale of the first 3D model, added if the footprint has none."""
    if not footprint_models(fp):
        set_model(fp, file_name)
    model = footprint_models(fp)[0]
    value = ["scale", ["xyz", *[f"{scale:g}"] * 3]]
    old = find(model, "scale")
    if old is None:
        model.append(value)
    else:
        old[:] = value


_MODEL_PATH = re.compile(r'\(model\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


def model_paths(text: str) -> List[str]:
    """3D paths written in the text of a footprint file, much quicker than parsing it."""
    return [re.sub(r"\\(.)", r"\1", quoted) if quoted else bare
            for quoted, bare in _MODEL_PATH.findall(text)]


def model_basename(model: Node) -> str:
    p = str(model[1]).replace("\\", "/")
    return p.rsplit("/", 1)[-1]
