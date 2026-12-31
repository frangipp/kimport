"""Makes the symbols and footprints of an import follow one standard: a configuration of
``rules.py``, which says which rules are on and with which values.

Each rule looks at one aspect. When something does not follow the standard, the rule makes a
:class:`Fix`: what changes, and whether it is sure. Sure fixes are applied unless the user
unticks them; the others wait to be ticked.

:func:`standardize` always starts again from the items as they were in the archive, so a fix
can be undone at any time. Nothing is written to a library here.

Two things never change, whatever the rule: the position and the size of the pads, and which
pad number belongs to which pin name. This is checked after each fix, and a fix that breaks it
is dropped.

:func:`compute` works on copies and :func:`commit` puts the result in the plan, so that the
window can do the first one in the background.

The rules themselves are in ``symbols.py``, ``stacking.py``, ``footprints.py`` and ``model.py``.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import PurePath
from typing import Dict, List, Mapping, Optional, Tuple

from kimport.importing.plan import STEP_EXTENSIONS, ImportPlan
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node, QStr
from kimport.standard.drawing import footprint_text
from kimport.standard.fixes import Context, Fix, RuleFunction, State, Unsure, untouchable
from kimport.standard.footprints import FOOTPRINT_RULES, is_connector
from kimport.standard.model import place_model
from kimport.standard.rules import Value, clean
from kimport.standard.stacking import merge_pins
from kimport.standard.symbols import SYMBOL_RULES

SYMBOL, FOOTPRINT, MODEL = "symbol", "footprint", "model"
LABEL = {SYMBOL: "symbol", FOOTPRINT: "footprint", MODEL: "3D model"}


@dataclass
class Outcome:
    """Result of :func:`compute`, not in the plan yet."""
    state: State
    symbols: List[Tuple[object, str, Node]]      # item, its new name and content
    footprints: List[Tuple[object, str, Node]]


def standardize(plan: ImportPlan, options: Mapping[str, Value]) -> State:
    """Apply the rules to the items of ``plan``, from the state they had in the archive.
    The conflicts with the library must be checked again afterwards."""
    return commit(plan, compute(plan, options))


def compute(plan: ImportPlan, options: Mapping[str, Value]) -> Outcome:
    """What the rules make of ``plan``. Its items are not changed."""
    options = clean(options)
    known = plan.standard = plan.standard or State()
    for item in plan.items:
        if id(item) not in known.originals:
            known.originals[id(item)] = (item.name, item.node)
    for s in plan.symbols:
        known.links.setdefault(id(s), s.footprint)
    # The copies of the choices and the lists are ours, what is slow to read is shared.
    state = State(known.originals, dict(known.links), dict(known.choices), dict(known.names),
                  set(known.left_out), solids=known.solids, verdicts=known.verdicts,
                  options=options)
    out = Outcome(state, [], [])
    taken = {state.originals[id(s)][0] for s in plan.symbols} | {
        state.names[SYMBOL, id(s)] for s in plan.symbols if (SYMBOL, id(s)) in state.names}
    renamed: Dict[str, str] = {}
    for s in plan.symbols:
        name, node = state.originals[id(s)]
        ctx = Context(options, plan, taken=taken - {name})
        node = _run(state, options, "symbol", name, copy.deepcopy(node), SYMBOL_RULES, ctx)
        node = merge_pins(state, options, name, node)
        new = _rename_symbol(node, name, state.names.get((SYMBOL, id(s))))
        if new != name:
            renamed[name] = new
            taken = taken - {name} | {new}
        out.symbols.append((s, new, node))
    for _, _, node in out.symbols:
        parent = ki.symbol_extends(node)
        if parent in renamed:
            ki.set_extends(node, renamed[parent])
    for f in plan.footprints:
        name, node = state.originals[id(f)]
        node = copy.deepcopy(node)
        if id(f) not in state.left_out:            # nothing to fix in what is not imported
            ctx = Context(options, plan, connector=is_connector(plan, name, node))
            node = _run(state, options, "footprint", name, node, FOOTPRINT_RULES, ctx)
            node = place_model(plan, state, options, f, name, node)
        new = _rename_footprint(node, state.names.get((FOOTPRINT, id(f))))
        out.footprints.append((f, new, node))
    return out


def _rename_symbol(node: Node, original_name: str, wanted: Optional[str]) -> str:
    """The name chosen by the user, if any. The value was the name: it stays so."""
    now = ki.symbol_name(node)
    if wanted and wanted != now:
        ki.rename_symbol(node, wanted)
        if ki.get_property(node, "Value") in (now, original_name):
            ki.set_property(node, "Value", wanted)
    return wanted or now


def _rename_footprint(node: Node, wanted: Optional[str]) -> str:
    now = ki.footprint_name(node)
    if wanted and wanted != now:
        ki.rename_footprint(node, wanted)
        value = footprint_text(node, "value")
        if value is not None and str(value[2]) == now:
            value[2] = QStr(wanted)
    return wanted or now


def name_of(kind: str, item) -> str:
    """Name in the library of a symbol, a footprint, or the 3D file of a footprint."""
    return item.model_name if kind == MODEL else item.name


def rename(plan: ImportPlan, kind: str, item, name: str) -> str:
    """Choose the name of an item: the next :func:`compute` gives it. Returns why it is refused,
    if it is. ``kind``: symbol, footprint, or model for the 3D file of a footprint."""
    if kind == MODEL:
        suffix = PurePath(item.model_name).suffix
        name = name.strip()
        typed = PurePath(name).suffix
        if typed.lower() in (suffix.lower(), *(STEP_EXTENSIONS if suffix == ".step" else ())):
            name = name[:-len(typed)]
    if not name.strip():
        return "a name is needed"
    name = ki.sanitize_name(name) + (suffix if kind == MODEL else "")
    same = [item]                              # footprints may share a 3D file
    others = plan.symbols if kind == SYMBOL else plan.footprints
    if kind == MODEL:
        same = [f for f in others if f.model == item.model]
        others = [f for f in others if f.model is not None]
    if any(name_of(kind, x).lower() == name.lower() for x in others
           if all(x is not y for y in same)):
        return f"there is already a {LABEL[kind]} named {name} in this import"
    for x in same:
        plan.standard.names[kind, id(x)] = name
    return ""


def link(plan: ImportPlan, symbol, footprint) -> None:
    """Choose the footprint of a symbol: the next :func:`compute` links them."""
    state = plan.standard
    state.links[id(symbol)] = state.originals[id(footprint)][0]
    state.left_out.discard(id(footprint))


def leave_out(plan: ImportPlan, footprint, out: bool) -> bool:
    """Choose whether a footprint is imported. Returns False if this one has to be: a symbol
    needs it, or nothing else would be left."""
    state = plan.standard
    if not out:
        state.left_out.discard(id(footprint))
        return True
    others = [f for f in plan.footprints if f is not footprint and id(f) not in state.left_out]
    if (state.originals[id(footprint)][0] in state.links.values()
            or any(f is footprint for f in plan.linked()) or not (others or plan.symbols)):
        return False
    state.left_out.add(id(footprint))
    return True


def commit(plan: ImportPlan, outcome: Outcome) -> State:
    """Put the result of :func:`compute` in the plan."""
    state, new = plan.standard, outcome.state
    state.fixes, state.notes, state.options = new.fixes, new.notes, new.options
    names = {state.originals[id(f)][0]: name for f, name, _ in outcome.footprints}
    for s in plan.symbols:
        name = new.links.get(id(s), s.footprint)
        s.footprint = names.get(name, name)
    for f in plan.footprints:
        f.new_model_name = new.names.get((MODEL, id(f)), "")
        f.left_out = id(f) in new.left_out
        if f.left_out:
            f.conflict = f.resolution = None
    for item, name, node in outcome.symbols + outcome.footprints:
        if name != item.name:
            item.resolution = None     # the choice was about another item
        item.name, item.node = name, node
    state.revision += 1
    return state


def original(plan: ImportPlan, item) -> Tuple[str, Node]:
    """Name and content of an item as they were in the archive."""
    known = plan.standard.originals.get(id(item)) if plan.standard else None
    return known or (item.name, item.node)


def _run(state: State, options, kind: str, name: str, node: Node,
         functions: Mapping[str, RuleFunction], ctx: Context) -> Node:
    for rule, function in functions.items():
        if not options[rule]:
            continue
        trial = copy.deepcopy(node)
        text = function(trial, ctx)
        if not text:
            continue
        fix = Fix(rule, kind, name, str(text), not isinstance(text, Unsure),
                  note=getattr(text, "note", ""))
        state.fixes.append(fix)
        if not state.choices.get(fix.key, fix.sure):
            continue
        if untouchable(trial, rule) != untouchable(node, rule):
            fix.note = "dropped: it would have changed a pad, or the pad of a pin"
            continue
        fix.applied, node = True, trial
    return node
