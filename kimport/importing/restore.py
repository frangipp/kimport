"""Go back: undo a change, or bring the library back to one of its versions.

:func:`undo` and :func:`go_back` compare the library with what it must hold, and write nothing.
They return a :class:`Restoration`: plans for what comes back, and what must be removed. Both go
through the Review step, like any import or removal.

Undoing a change touches only its own items. If one of them has changed again since, the user
chooses: it is a conflict.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Collection, Dict, List, Optional

from kimport.importing.importer import Importer
from kimport.importing.plan import FootprintItem, ImportPlan, ModelItem, SymbolItem
from kimport.importing.sources import SourceInfo
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node
from kimport.libraries.library import Component
from kimport.libraries.versions import (FOOTPRINT, MODEL, SYMBOL, Difference, Key, Tree,
                                        Version)


@dataclass
class Restoration:
    plans: List[ImportPlan] = field(default_factory=list)      # one per component
    removed: Component = field(default_factory=Component)
    kept: List[str] = field(default_factory=list)    # to remove, but changed again since


# What the library holds now of an item that a version changed.
AFTER, BEFORE, MISSING, CHANGED = "as after", "as before", "missing", "changed since"


def state(d: Difference, now: Tree) -> str:
    content = now.get((d.kind, d.name))
    if content == d.after:
        return AFTER
    if content == d.before:
        return BEFORE
    return MISSING if content is None else CHANGED


def can_undo(d: Difference, now: Tree) -> bool:
    """False if it is undone already, or if the item was added then changed: it stays."""
    s = state(d, now)
    return s != BEFORE and not (s == CHANGED and d.before is None)


def undo(target: Importer, version: Version, only: Optional[Collection[Key]] = None
         ) -> Restoration:
    """Put the items that ``version`` changed (or some of them, ``only``) back as they were
    before it."""
    now = target.lib.versions.now()
    wanted: Dict[Key, Optional[str]] = {}
    changed, kept = set(), []
    for d in version.changes:
        key = (d.kind, d.name)
        if only is not None and key not in only:
            continue
        if can_undo(d, now):
            wanted[key] = d.before
            if state(d, now) == CHANGED:
                changed.add(key)
        elif state(d, now) == CHANGED:
            kept.append(d.name)
    out = _restoration(target, wanted, version.before or {}, now, changed,
                       f"version {version.before_number}", version.symbol_format)
    out.kept = kept
    return out


def go_back(target: Importer, version: Version) -> Restoration:
    """Make the library what it was in ``version``."""
    now = target.lib.versions.now()
    wanted = {k: version.tree.get(k) for k in {**now, **version.tree}
              if version.tree.get(k) != now.get(k)}
    return _restoration(target, wanted, version.tree, now, set(), f"version {version.number}",
                        version.symbol_format)


def _restoration(target: Importer, wanted: Dict[Key, Optional[str]], tree: Tree, now: Tree,
                 changed: set, label: str, symbol_format: str) -> Restoration:
    """``wanted``: content that each item must have (None: removed). ``tree``: the version they
    come from. ``changed``: the items that need a choice of the user."""
    versions, out = target.lib.versions, Restoration()
    back = {k: x for k, x in wanted.items() if x is not None}
    for (kind, name), content in wanted.items():
        if content is None:
            getattr(out.removed, kind + "s").append(name)
    nodes: Dict[Key, Node] = {}
    todo = [k for k in back if k[0] != MODEL]
    while todo:                                # with what they need and the library has lost
        key = todo.pop()
        nodes[key] = versions.node(key[0], back[key])
        for need in _needs(target, key, nodes[key]):
            if need not in back and need not in now and need in tree:
                back[need] = tree[need]
                if need[0] != MODEL:
                    todo.append(need)

    placed = set()
    files: Dict[Key, bytes] = {k: versions.read(x) for k, x in back.items() if k[0] == MODEL}

    def take(key: Key, plan: ImportPlan) -> None:
        """Put an item in a plan, after the ones it needs."""
        if key in placed or key not in back:
            return
        placed.add(key)
        kind, name = key
        if kind != MODEL:
            for need in _needs(target, key, nodes[key]):
                take(need, plan)
        if kind == SYMBOL:
            link = (ki.get_property(nodes[key], "Footprint") or "").rpartition(":")[2]
            linked = any(f.name == link for f in plan.footprints)
            item = SymbolItem(name, nodes[key], link if linked else None)
            plan.symbols.append(item)
        elif kind == FOOTPRINT:
            item = FootprintItem(name, nodes[key])
            plan.footprints.append(item)
        else:
            if plan._tmp is None:
                plan._tmp = tempfile.TemporaryDirectory(prefix="kimport_")
            path = Path(plan._tmp.name) / name
            path.write_bytes(files[key])
            item = ModelItem(name, path)
            plan.models.append(item)
        if key not in changed:                 # nothing is lost: it is in the history
            item.resolution = "replace"

    try:
        for kind in (SYMBOL, FOOTPRINT, MODEL):
            # A symbol that others derive from comes with the first of them.
            for key in sorted((k for k in back if k[0] == kind), key=lambda k: (
                    kind == SYMBOL and ki.symbol_extends(nodes[k]) is None, k[1].lower())):
                if key in placed:
                    continue
                plan = ImportPlan(archive=Path(label), reference=key[1], source=SourceInfo(),
                                  from_version=label)
                plan.symbol_lib_version = symbol_format
                out.plans.append(plan)
                take(key, plan)
                target.check_conflicts(plan)
    except Exception:
        for plan in out.plans:
            plan.cleanup()
        raise
    out.plans.sort(key=lambda p: p.reference.lower())
    return out


def _needs(target: Importer, key: Key, node: Node) -> List[Key]:
    """Items of the library that a symbol or a footprint refers to."""
    lib = target.lib
    if key[0] == FOOTPRINT:
        names = ((ki.model_basename(m), str(m[1])) for m in ki.footprint_models(node))
        return [(MODEL, name) for name, path in names
                if path == lib.model_ref(lib.model_dir / name)]
    out: List[Key] = []
    parent = ki.symbol_extends(node)
    if parent:
        out.append((SYMBOL, parent))
    nick, _, footprint = (ki.get_property(node, "Footprint") or "").rpartition(":")
    if footprint and nick in ("", lib.name):
        out.append((FOOTPRINT, footprint))
    return out
