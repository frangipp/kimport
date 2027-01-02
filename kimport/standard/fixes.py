"""What the rules share: a fix, the state kept in the plan, and what a fix must never change."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple

from kimport.importing.plan import ImportPlan
from kimport.kicad.pins import base_name, pad_numbers, pin_text, pins_of
from kimport.kicad.sexpr import Node, dumps, find, find_all, head
from kimport.standard import placement
from kimport.standard.rules import MERGE, Values


@dataclass
class Fix:
    rule: str
    kind: str                    # symbol | footprint | model
    item: str                    # name in the archive
    text: str                    # what changes
    sure: bool = True
    applied: bool = False
    note: str = ""               # why it is not sure, or why it was dropped
    part: str = ""               # what it is about, for a rule that makes several fixes

    @property
    def key(self) -> Tuple[str, str, str]:
        return self.rule, self.item, self.part

    @property
    def doubtful(self) -> bool:
        """The user should look at it."""
        return bool(self.note) or not self.sure


@dataclass
class State:
    """What the standardization knows of a plan (``ImportPlan.standard``)."""
    originals: Dict[int, Tuple[str, Node]] = field(default_factory=dict)  # id(item) -> as read
    links: Dict[int, Optional[str]] = field(default_factory=dict)  # id(symbol) -> footprint
    choices: Dict[Tuple[str, str, str], bool] = field(default_factory=dict)    # ticked by the user
    names: Dict[Tuple[str, int], str] = field(default_factory=dict)  # (kind, id(item)) -> chosen
    left_out: Set[int] = field(default_factory=set)     # id(footprint) that the user does not want
    fixes: List[Fix] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    solids: Dict[int, object] = field(default_factory=dict)  # id(item) -> 3D shape, or why not
    verdicts: Dict[int, placement.Verdict] = field(default_factory=dict)
    revision: int = 0            # changes with the content of the items
    options: Values = field(default_factory=dict)            # configuration in use

    def ticked(self, fix: Fix) -> bool:
        """What the user chose. Until then, a doubt leaves a fix out, except for the position
        of a 3D model: the one found is usually better than the one of the archive."""
        return self.choices.get(fix.key, fix.sure or fix.kind == "model")


class Noted(str):
    """Text of a fix, with something the user should know in ``note``."""
    note = ""


class Unsure(Noted):
    """The same, for a fix the user must confirm."""


def noted(text: str, note: str, kind=Noted) -> Noted:
    out = kind(text)
    out.note = note
    return out


def unsure(text: str, note: str) -> Noted:
    return noted(text, note, Unsure)


@dataclass
class Context:
    options: Values
    plan: ImportPlan
    taken: set = field(default_factory=set)
    connector: bool = False


RuleFunction = Callable[[Node, Context], Optional[str]]


def original_symbols(plan: ImportPlan, footprint: str) -> List[Node]:
    """The symbols of a footprint, as they were in the archive."""
    state = plan.standard or State()
    return [state.originals.get(id(s), (s.name, s.node))[1] for s in plan.symbols
            if state.links.get(id(s), s.footprint) == footprint]


def untouchable(node: Node, rule: str) -> List[Tuple]:
    """What a fix must leave as it is. Pads: number, position and size. Pins: which name each
    pad number has (stacking takes the number off names like VSS_1)."""
    if head(node) == "symbol":
        return sorted((n, base_name(pin) if rule == MERGE
                       else pin_text(pin, "name"))
                      for _, pin in pins_of(node) for n in pad_numbers(pin))
    return [(str(p[1]), dumps(find(p, "at") or []), dumps(find(p, "size") or []))
            for p in find_all(node, "pad")]
