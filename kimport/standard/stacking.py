"""The "stack similar pins" rule: one pin for all the pads of a signal."""

from __future__ import annotations

import copy
import math
import re
from typing import List, Optional, Tuple

from kimport.kicad.sexpr import Node, QStr, find, find_all, head
from kimport.standard.drawing import is_hidden, set_font
from kimport.standard.fixes import Fix, State, untouchable
from kimport.standard.pins import (base_name, over_a_pin, pad_numbers, pin_ends, pin_lines,
                                   pin_text, pins_of, units_of)
from kimport.standard.rules import MERGE

ROOM = 7.62                 # mm around a stacked pin, enough for a number on several lines
_NOT_CONNECTED = re.compile(r"(NC|N\.C\.?|DNC|DNU|RES|RSVD?|RESERVED)$", re.I)
_GROUND = re.compile(r"([ADPS]|EP_?)?GND[ADPS]?|VSS[A-Z]?|VEE|EP|EPAD|PAD|THERMAL(_?PAD)?|"
                     r"SHIELD|SH|SHELL", re.I)
_SUPPLY = re.compile(r"[ADPL]?V(DD|CC|IN|BAT|BUS|SYS|S|PP)[A-Z]?|[AP]VIN", re.I)


def merge_pins(state: State, options, name: str, sym: Node) -> Node:
    """One pin for all those that carry the same signal, with their numbers in brackets,
    ``[A2,E3,E6]``: KiCad 10 connects it to every pad. One fix per signal."""
    if not options[MERGE]:
        return sym
    keys = []
    for suffix, pin in pins_of(sym):
        key = _signal(suffix, pin)
        if key and key not in keys:
            keys.append(key)
    for key in keys:
        trial = copy.deepcopy(sym)
        pins = [p for suffix, p in pins_of(trial) if _signal(suffix, p) == key]
        if len(pins) < 2:
            continue
        signal = key[1]
        names = list(dict.fromkeys(pin_text(p, "name") for p in pins))
        stacked = _stack(trial, pins, signal, options)
        fix = Fix(MERGE, "symbol", name, f"{', '.join(names)} → {stacked}",
                  *_same_signal(signal, len(names) > 1), part=signal)
        state.fixes.append(fix)
        if not state.choices.get(fix.key, fix.sure):
            continue
        if untouchable(trial, MERGE) != untouchable(sym, MERGE):
            fix.note = "dropped: it would have changed the pad of a pin"
            continue
        fix.applied, sym = True, trial
    return sym


def _signal(suffix: str, pin: Node) -> Optional[Tuple[str, str]]:
    """Pins with the same result may be stacked: unit, and name without its number."""
    base = base_name(pin)
    if (pin_ends(pin) is None or base in ("", "~") or _NOT_CONNECTED.match(base)
            or str(pin[1]) == "no_connect" or not pad_numbers(pin)):
        return None
    return suffix, base


def _natural(text: str) -> List:
    """Sort key: A2 before A10."""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|\D+", text)]


def _same_signal(name: str, numbered: bool) -> Tuple[bool, bool, str]:
    """``sure``, ``applied`` and ``note`` of a fix. Two outputs or two inputs of the same name
    may belong to two channels: only grounds and supplies are sure."""
    if _GROUND.fullmatch(name) or _SUPPLY.fullmatch(name):
        return True, False, ""
    return False, False, ("their names differ by a number: " if numbered else "") + \
        "check in the datasheet that these pads are the same signal"


def _stack(sym: Node, pins: List[Node], name: str, options) -> str:
    """Keep one of ``pins`` for all of them; returns its new name and number. KiCad writes a
    long number on several lines, over the pins nearby: the pin with the most room stays, then
    the highest. No room is needed if the number is hidden."""
    shown = [p for p in pins if not is_hidden(p)] or pins
    members = {id(p) for p in pins}
    units = [find_all(unit, "pin") for _, unit in units_of(sym)]
    ends = [pin_ends(p) for unit in units if any(id(p) in members for p in unit)
            for p in unit if id(p) not in members and not is_hidden(p) and pin_ends(p)]

    def rank(pin: Node):
        outer, _, angle = pin_ends(pin)
        if options["stack_hide"]:
            return 0, -outer[1], outer[0]
        room = min((math.dist(outer, e[0]) for e in ends if e[2] == angle), default=ROOM)
        return -round(min(room, ROOM), 3), -outer[1], outer[0]

    first = min(shown, key=rank)
    others = {id(p) for p in pins if p is not first}
    kept = pin_ends(first)
    lines = pin_lines(p for p in pins if id(p) in others and pin_ends(p) != kept)
    for _, unit in units_of(sym):         # the pins that go, and their arrows
        unit[:] = [n for n in unit if id(n) not in others
                   and (head(n) != "polyline" or not over_a_pin(lines, n))]
    # The type that says most: some providers write "passive" everywhere.
    kinds = [str(p[1]) for p in pins]
    first[1] = min(kinds, key=lambda k: {"power_in": 0, "power_out": 1, "passive": 3,
                                         "unspecified": 4}.get(k, 2))
    numbers = sorted({n for p in pins for n in pad_numbers(p)}, key=_natural)
    name += f"[{len(numbers)}]" if options["stack_count"] else ""
    find(first, "name")[1] = QStr(name)
    find(first, "number")[1] = QStr(f"[{','.join(numbers)}]")
    if options["stack_hide"]:
        set_font(find(first, "number"), 0)
    return f"{name} [{', '.join(numbers)}]"
