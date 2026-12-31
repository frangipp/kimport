"""Checks the link between a symbol and its footprint, before the import: there is one, and the
pins of the symbol go with the pads of the footprint.

KiCad links them by their number alone. A pin whose number is on no pad is not connected on the
board, and a pad whose number is on no pin gets no net. Nothing says so while the schematic is
drawn, so kimport does.

What is normal is left out: "no connect" pins without a pad, several pads or several pins with
the same number, pads without a number, holes without copper, vias under a thermal pad, and
mounting tabs (``MP``, ``SH1``...) of a component whose pins only have numbers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, NamedTuple, Optional

from kimport.kicad import items as ki
from kimport.kicad.geometry import Pad, pads
from kimport.kicad.pins import natural, pad_numbers, pin_text, pins_of
from kimport.kicad.sexpr import Node

TITLE = "Pins and pads do not match: correct the footprint by hand"
SHOWN = 8                   # numbers written in a message, the others are counted
_TAB = re.compile(r"(MP|MH|MNT|MTG|SH|SHIELD)\d*|[BHMPS]\d+", re.I)


class Contact(NamedTuple):
    """What a symbol says of a pad number."""
    name: str
    used: bool              # False for a pin of the type "no connect"


Contacts = Dict[str, Contact]


@dataclass(frozen=True)
class Mismatch:
    """A symbol and a footprint that do not go together."""
    symbol: str
    footprint: str
    pins: List[str]         # pins without a pad: number, and name in brackets
    pads: List[str]         # numbers of the pads without a pin

    def texts(self, named: bool = False) -> List[str]:
        """One line for the symbol, one for the footprint. ``named``: with their names."""
        symbol, footprint = (f" {self.symbol}", f" {self.footprint}") if named else ("", "")
        out = []
        if self.pins:
            out.append(f"Symbol{symbol}: the footprint{footprint} has no pad for "
                       f"pin{'s' if len(self.pins) > 1 else ''} {_some(self.pins)}")
        if self.pads:
            out.append(f"Footprint{footprint}: the symbol{symbol} has no pin for "
                       f"pad{'s' if len(self.pads) > 1 else ''} {_some(self.pads)}")
        return out


def _some(names: List[str]) -> str:
    more = len(names) - SHOWN
    return ", ".join(names[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def pins_by_number(symbols: Iterable[Node]) -> Dict[str, Contacts]:
    """For each symbol, the pin that goes to each pad number. A derived symbol has the pins of
    its parent."""
    nodes = {ki.symbol_name(s): s for s in symbols}
    out = {}
    for name, node in nodes.items():
        seen, parent = {name}, ki.symbol_extends(node)
        while parent in nodes and parent not in seen:
            seen.add(parent)
            node = nodes[parent]
            parent = ki.symbol_extends(node)
        if parent is None:                              # its parent is not here: nothing to say
            out[name] = {number: Contact(pin_text(pin, "name"), str(pin[1]) != "no_connect")
                         for _, pin in pins_of(node) for number in pad_numbers(pin) or [""]}
    return out


def compare(symbol: str, pins: Contacts, footprint: str,
            fp_pads: List[Pad]) -> Optional[Mismatch]:
    """``None`` if each pin has its pad and each pad its pin."""
    numbers = {p.number for p in fp_pads if p.kind != "np_thru_hole"}      # it has no copper
    lost = sorted((n for n, pin in pins.items() if pin.used and n not in numbers), key=natural)
    alone = {p.number for p in fp_pads if _is_contact(p)} - set(pins)
    if not lost and all(n.isdigit() for n in pins):     # letters are not the names of contacts
        alone = {n for n in alone if not _TAB.fullmatch(n)}
    if not lost and not alone:
        return None
    return Mismatch(symbol, footprint, [_pin(n, pins[n].name) for n in lost],
                    sorted(alone, key=natural))


def _pin(number: str, name: str) -> str:
    return (number or "without number") + (f" ({name})" if name not in ("", "~", number) else "")


def _is_contact(pad: Pad) -> bool:
    """Something is soldered there: not a hole without copper, nor a via, which the solder mask
    covers on both sides."""
    return bool(pad.number) and pad.kind != "np_thru_hole" and not (
        pad.kind == "thru_hole" and bool(pad.layers)
        and not any(layer.endswith(".Mask") for layer in pad.layers))


def without_footprint(plan) -> List[str]:
    """Names of the symbols without a footprint, though the import has some: a choice to make,
    nothing is wrong in the archive."""
    return [s.name for s in plan.symbols if s.footprint is None
            and any(not f.left_out for f in plan.footprints)
            and ki.symbol_extends(s.node) is None]      # a derived symbol has the one of its parent


def unlinked(plan) -> List[str]:
    """What :func:`without_footprint` finds, as texts."""
    names = _some([f.name for f in plan.footprints if not f.left_out])
    return [f"{name}: footprint to choose, in the Standardize step or in KiCad ({names})"
            for name in without_footprint(plan)]


def errors(plan, library=None) -> List[str]:
    """What :func:`check` finds, as short texts, to show in red under ``TITLE``. The names
    are given only when there are several symbols."""
    return [text for m in check(plan, library) for text in m.texts(len(plan.symbols) > 1)]


def check(plan, library=None) -> List[Mismatch]:
    """The symbols of an :class:`ImportPlan` that do not go with their footprint, as they are
    now. A symbol without a footprint in the archive cannot be checked.

    With ``library`` (a :class:`LibraryContent`), an item in conflict for which the user keeps
    the existing one is replaced by that one."""
    pins = pins_by_number(s.node for s in plan.symbols)
    found = []
    for s in plan.symbols:
        fp = plan.footprint_of(s)
        if fp is None or (_kept(s, library) and _kept(fp, library)):
            continue
        if _kept(s, library):
            linked = library.symbols.get(s.name) == fp.name
            s_pins = library.pins.get(s.name) if linked else None
        else:
            s_pins = pins.get(s.name)
        fp_pads = library.pads.get(fp.name) if _kept(fp, library) else pads(fp.node)
        if s_pins is not None and fp_pads is not None:
            found.append(compare(s.name, s_pins, fp.name, fp_pads))
    return [m for m in found if m is not None]


def _kept(item, library) -> bool:
    return library is not None and item.conflict == "different" and item.resolution == "skip"
