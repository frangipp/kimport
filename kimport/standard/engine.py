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
from typing import Dict, List, Mapping, Tuple

from kimport.importing.plan import ImportPlan
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node
from kimport.standard.fixes import Context, Fix, RuleFunction, State, Unsure, untouchable
from kimport.standard.footprints import FOOTPRINT_RULES, is_connector
from kimport.standard.model import place_model
from kimport.standard.rules import Value, clean
from kimport.standard.stacking import merge_pins
from kimport.standard.symbols import SYMBOL_RULES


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
    # The copies of the choices and the lists are ours, what is slow to read is shared.
    state = State(known.originals, dict(known.choices), solids=known.solids,
                  verdicts=known.verdicts, options=options)
    out = Outcome(state, [], [])
    taken = {state.originals[id(s)][0] for s in plan.symbols}
    renamed: Dict[str, str] = {}
    for s in plan.symbols:
        name, node = state.originals[id(s)]
        ctx = Context(options, plan, taken=taken - {name})
        node = _run(state, options, "symbol", name, copy.deepcopy(node), SYMBOL_RULES, ctx)
        node = merge_pins(state, options, name, node)
        new = ki.symbol_name(node)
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
        ctx = Context(options, plan, connector=is_connector(plan, name, node))
        node = _run(state, options, "footprint", name, copy.deepcopy(node), FOOTPRINT_RULES, ctx)
        out.footprints.append((f, f.name, place_model(plan, state, options, f, name, node)))
    return out


def commit(plan: ImportPlan, outcome: Outcome) -> State:
    """Put the result of :func:`compute` in the plan."""
    state, new = plan.standard, outcome.state
    state.fixes, state.notes, state.options = new.fixes, new.notes, new.options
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
