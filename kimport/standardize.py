"""Makes the symbols and footprints of an import follow one standard: the KiCad Library
Convention (https://klc.kicad.org).

Each :class:`Rule` looks at one aspect. When something does not follow the standard, the
rule makes a :class:`Fix`: what changes, and whether it is sure. Sure fixes are applied
unless the user unticks them; the others wait to be ticked.

:func:`standardize` always starts again from the items as they were in the archive, so a fix
can be undone at any time. Nothing is written to a library here.

Pads and pins are never changed. This is checked after each fix, and a fix that breaks the
rule is dropped. Three rules are allowed one change each, and are checked on the rest:

* "Rounded pads" turns rectangles into rounded rectangles of the same size;
* "Solder mask" sets the expansion of the solder mask;
* "Merge similar pins", off by default, moves and renames pins. It keeps every pin, with its
  number and its type, so every pad stays connected.

:func:`compute` works on copies and :func:`commit` puts the result in the plan, so that the
window can do the first one in the background.
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from . import geometry as geo
from . import kicad_items as ki
from . import placement
from .geometry import Box, fmt
from .importer import FootprintItem, ImportPlan
from .sexpr import Node, QStr, dumps, find, find_all, head
from .step_model import StepError, read_solids

KEEP_REFERENCES = "keep_references"     # option of the rule "fields"
MERGE = "merge_pins"

TEXT = 1.27                 # symbols: text size (S3.2)
BODY_LINE = 0.254           # symbols: outline (S3.3)
PIN_NAME_OFFSET = 0.508     # symbols: (S3.6)
SILK_LINE, FAB_LINE, COURTYARD_LINE = 0.12, 0.1, 0.05    # footprints (F5.1, F5.2, F5.3)
FP_TEXT, FP_TEXT_LINE = 1.0, 0.15
PAD_RATIO, PAD_RADIUS = 0.125, 0.25    # corner: share of the short side, longest radius
MASK = 0.05                 # solder mask expansion
MASK_USUAL = 0.2            # beyond this (or below 0), a pad has its own value for a reason
MASK_WEB = 0.1              # thinner solder mask between two pads may not hold
DOT = 0.5                   # footprints: smaller drawings are marks, left as they are


@dataclass(frozen=True)
class Rule:
    id: str
    kind: str                    # symbol | footprint | model
    label: str
    help: str
    default: bool = True


RULES = (
    Rule("name", "symbol", "Name and value",
         "The symbol takes the manufacturer's part number as its name and value"),
    Rule("fields", "symbol", "Fields",
         "Keep the standard fields only, hidden and at the origin; fill in an empty "
         "description or datasheet from the other fields"),
    Rule(KEEP_REFERENCES, "symbol", "Keep the order references",
         "Keep the manufacturer, its part number and the distributor part numbers, under "
         "uniform names. The convention does not allow them.", default=False),
    Rule("prefix", "symbol", "Reference prefix", "U for a circuit, J for a connector…"),
    Rule("text", "symbol", "Text size and position",
         "Text of 1.27 mm, reference and value above the body"),
    Rule("body", "symbol", "Body", "Outline of 0.254 mm, filled with the background colour"),
    Rule("arrows", "symbol", "Arrows over the pins",
         "Remove the small arrows some providers draw on the pins"),
    Rule(MERGE, "symbol", "Merge similar pins",
         "Several GND pins become one, named GND[5] for five pins. They are stacked at the "
         "same place, and the pad numbers are hidden with a text size of 0. Every pad stays "
         "connected.", default=False),
    Rule("round_pads", "footprint", "Rounded pads",
         "Rectangular pads get rounded corners: 12.5 % of the short side, 0.25 mm at most. "
         "Their size and position stay the same."),
    Rule("mask", "footprint", "Solder mask +0.05 mm",
         "The opening in the solder mask is 0.05 mm larger than the pad, on each side"),
    Rule("courtyard", "footprint", "Courtyard",
         "Rectangle around the pads and the body, with the margin of the convention"),
    Rule("lines", "footprint", "Line widths",
         "0.12 mm on the silkscreen, 0.10 mm on the fabrication layer"),
    Rule("fp_text", "footprint", "Texts",
         "Reference above the part, value under it, and a copy of the reference on the "
         "fabrication layer"),
    Rule("model", "model", "3D model position",
         "Lay the model on the board, its contacts on the pads"),
)
BY_ID = {r.id: r for r in RULES}


def rule_on(options: Mapping[str, bool], rule: str) -> bool:
    """Is a rule on, given the choices saved for a library?"""
    return bool(options.get(rule, BY_ID[rule].default))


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


@dataclass
class State:
    """What the standardization knows of a plan (``ImportPlan.standard``)."""
    originals: Dict[int, Tuple[str, Node]] = field(default_factory=dict)  # id(item) -> as read
    choices: Dict[Tuple[str, str, str], bool] = field(default_factory=dict)    # ticked by the user
    fixes: List[Fix] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    solids: Dict[int, object] = field(default_factory=dict)  # id(item) -> 3D shape, or why not
    verdicts: Dict[int, placement.Verdict] = field(default_factory=dict)
    revision: int = 0            # changes with the content of the items
    options: Dict[str, bool] = field(default_factory=dict)   # rules in use


@dataclass
class Outcome:
    """Result of :func:`compute`, not in the plan yet."""
    state: State
    symbols: List[Tuple[object, str, Node]]      # item, its new name and content
    footprints: List[Tuple[object, str, Node]]


class _Noted(str):
    """Text of a fix, with something the user should know in ``note``."""
    note = ""


class _Unsure(_Noted):
    """The same, for a fix the user must confirm."""


def _noted(text: str, note: str, kind=_Noted) -> _Noted:
    out = kind(text)
    out.note = note
    return out


def _unsure(text: str, note: str) -> _Noted:
    return _noted(text, note, _Unsure)


def standardize(plan: ImportPlan, options: Mapping[str, bool]) -> State:
    """Apply the rules to the items of ``plan``, from the state they had in the archive.
    The conflicts with the library must be checked again afterwards."""
    return commit(plan, compute(plan, options))


def rules_in_use(options: Mapping[str, bool]) -> Dict[str, bool]:
    return {r.id: rule_on(options, r.id) for r in RULES}


def compute(plan: ImportPlan, options: Mapping[str, bool]) -> Outcome:
    """What the rules make of ``plan``. Its items are not changed."""
    known = plan.standard = plan.standard or State()
    for item in plan.items:
        if id(item) not in known.originals:
            known.originals[id(item)] = (item.name, item.node)
    # The copies of the choices and the lists are ours, what is slow to read is shared.
    state = State(known.originals, dict(known.choices), solids=known.solids,
                  verdicts=known.verdicts, options=rules_in_use(options))
    out = Outcome(state, [], [])
    taken = {state.originals[id(s)][0] for s in plan.symbols}
    renamed: Dict[str, str] = {}
    for s in plan.symbols:
        name, node = state.originals[id(s)]
        ctx = _Context(options, plan, taken=taken - {name})
        node = _run(state, options, "symbol", name, copy.deepcopy(node), SYMBOL_RULES, ctx)
        node = _merge_pins(state, options, name, node)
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
        ctx = _Context(options, plan, connector=_is_connector(plan, name, node))
        node = _run(state, options, "footprint", name, copy.deepcopy(node), FOOTPRINT_RULES, ctx)
        out.footprints.append((f, f.name, _place_model(plan, state, options, f, name, node)))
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


@dataclass
class _Context:
    options: Mapping[str, bool]
    plan: ImportPlan
    taken: set = field(default_factory=set)
    connector: bool = False


RuleFunction = Callable[[Node, _Context], Optional[str]]


def _run(state: State, options, kind: str, name: str, node: Node,
         functions: Mapping[str, RuleFunction], ctx: _Context) -> Node:
    for rule, function in functions.items():
        if not rule_on(options, rule):
            continue
        trial = copy.deepcopy(node)
        text = function(trial, ctx)
        if not text:
            continue
        fix = Fix(rule, kind, name, str(text), not isinstance(text, _Unsure),
                  note=getattr(text, "note", ""))
        state.fixes.append(fix)
        if not state.choices.get(fix.key, fix.sure):
            continue
        if _untouchable(trial, rule) != _untouchable(node, rule):
            fix.note = "dropped: it would have changed a pad or a pin"
            continue
        fix.applied, node = True, trial
    return node


def _untouchable(node: Node, rule: str = "") -> List[str]:
    """Everything a fix must leave as it is: pads (but for the one thing ``rule`` is there to
    change), and pins without their text sizes."""
    if head(node) == "symbol":
        return sorted(f"{unit} {pin[1:3]} {_pin_text(pin, 'name')!r} {_pin_text(pin, 'number')!r} "
                      + " ".join(dumps(c) for c in pin[3:] if isinstance(c, list)
                                 and head(c) not in ("name", "number"))
                      + " ".join(c for c in pin[3:] if not isinstance(c, list))
                      for unit, pin in _pins(node))
    if rule == "round_pads":
        return [dumps([*p[:3], "rect" if p[3] == "roundrect" else p[3],
                       *(c for c in p[4:] if head(c) != "roundrect_rratio")])
                for p in find_all(node, "pad")]
    if rule == "mask":
        return [dumps([c for c in p if head(c) != "solder_mask_margin"])
                for p in find_all(node, "pad")]
    return [dumps(p) for p in find_all(node, "pad")]


def _pin_text(pin: Node, what: str) -> str:
    n = find(pin, what)
    return str(n[1]) if n and len(n) > 1 else ""


# ===================================================================== symbols
def _units(sym: Node) -> List[Tuple[str, Node]]:
    """The symbol itself and its units (``_1_1``), which hold pins and drawings."""
    name = ki.symbol_name(sym)
    return [("", sym)] + [(str(u[1])[len(name):], u) for u in find_all(sym, "symbol")]


def _pins(sym: Node) -> List[Tuple[str, Node]]:
    return [(suffix, p) for suffix, u in _units(sym) for p in find_all(u, "pin")]


def _pin_ends(pin: Node) -> Optional[Tuple[Tuple[float, float], Tuple[float, float], float]]:
    """Connection point, end on the body, angle."""
    at, length = geo.numbers(find(pin, "at")), geo.numbers(find(pin, "length"))
    if len(at) < 2:
        return None
    angle = at[2] if len(at) > 2 else 0.0
    size = length[0] if length else 0.0
    dx, dy = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}.get(round(angle) % 360, (1, 0))
    return (at[0], at[1]), (at[0] + dx * size, at[1] + dy * size), angle


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


# Names used by the providers for the same information.
_MPN = {"mpn", "mp", "manufacturerpartnumber", "manufacturerpartno", "mfrpartnumber", "mfrpn",
        "mfgpartno", "mfgpartnumber"}
_MANUFACTURER = {"manufacturer", "manufacturername", "mf", "mfr", "mfg", "mfgname"}
_DESCRIPTION = ("description", "desc", "kidescription")
_DATASHEET = ("datasheeturl", "datasheetlink", "documentation")
_DISTRIBUTORS = (("mouser", "Mouser"), ("digikey", "Digi-Key"), ("lcsc", "LCSC"),
                 ("jlcpcb", "LCSC"), ("farnell", "Farnell"), ("newark", "Newark"),
                 ("arrow", "Arrow"), ("rspart", "RS"), ("rsstock", "RS"), ("tme", "TME"))
_NOT_A_NUMBER = ("price", "stock", "url", "link", "availability")
_STANDARD = {"Reference", "Value", "Footprint", "Datasheet", "Description"}


def _is_standard(name: str) -> bool:
    return name in _STANDARD or name.startswith(("ki_", "Sim."))


def _first(sym: Node, names) -> str:
    for k, v in ki.properties(sym).items():
        if _plain(k) in names and v.strip(" ~"):
            return v.strip()
    return ""


def _name(sym: Node, ctx: _Context) -> Optional[str]:
    old, value = ki.symbol_name(sym), ki.get_property(sym, "Value")
    mpn = _first(sym, _MPN)
    new = ki.sanitize_name(mpn) if mpn else old
    if new in ctx.taken:
        new = old
    changes = []
    if new != old:
        ki.rename_symbol(sym, new)
        changes.append(f"name {old} → {new}")
    if value is not None and value != new and not ki.symbol_extends(sym):
        ki.set_property(sym, "Value", new)
        if value != old:
            changes.append(f"value {value or '(empty)'} → {new}")
        elif not changes:
            changes.append(f"value → {new}")
    text = ", ".join(changes)
    a, b = _plain(old), _plain(new)
    if text and not (a in b or b in a):
        return _unsure(text, "the part number is very different from the name")
    return text


def _fields(sym: Node, ctx: _Context) -> Optional[str]:
    keep = rule_on(ctx.options, KEEP_REFERENCES)
    done = []
    version_8 = any(str(p[1]) == "Description" for p in find_all(sym, "property"))
    where = "Description" if version_8 or ki.lib_version_at_least(
        ctx.plan.symbol_lib_version, 20231120) else "ki_description"
    if not (ki.get_property(sym, where) or "").strip():
        text = _first(sym, _DESCRIPTION)
        if text:
            ki.set_property(sym, where, text)
            done.append("description filled in")
    if not (ki.get_property(sym, "Datasheet") or "").strip(" ~"):
        url = _first(sym, _DATASHEET)
        if url:
            ki.set_property(sym, "Datasheet", url)
            done.append("datasheet filled in")
    removed, kept = [], []
    seen = set()
    for p in list(find_all(sym, "property")):
        name = str(p[1])
        if _is_standard(name):
            continue
        new = _order_name(name) if keep and str(p[2]).strip(" ~") else None
        if new and new not in seen:
            seen.add(new)
            if new != name:
                kept.append(f"{name} → {new}")
                p[1] = QStr(new)
        else:
            removed.append(name)
            sym.remove(p)
    if removed:
        done.append(f"{len(removed)} removed ({', '.join(removed)})")
    if kept:
        done.append("renamed " + ", ".join(kept))
    moved = 0
    for p in find_all(sym, "property"):
        if str(p[1]) in ("Reference", "Value"):
            continue
        if geo.numbers(find(p, "at"))[:2] not in ([0.0, 0.0], []):
            _set_at(p, 0, 0)
            moved += 1
        if not _hidden(p):
            _set_hidden(p, True)
            moved += 1
    if moved:
        done.append("hidden fields put back at the origin")
    return ", ".join(done)


def _order_name(name: str) -> Optional[str]:
    plain = _plain(name)
    if plain in _MPN:
        return "MPN"
    if plain in _MANUFACTURER:
        return "Manufacturer"
    if any(w in plain for w in _NOT_A_NUMBER):
        return None
    for start, label in _DISTRIBUTORS:
        if plain.startswith(start):
            return f"{label} Part Number"
    return None


_PREFIXES = {"IC": "U", "P": "J", "CN": "J", "CON": "J", "CONN": "J", "X": "Y", "XTAL": "Y"}


def _prefix(sym: Node, ctx: _Context) -> Optional[str]:
    old = ki.get_property(sym, "Reference")
    new = _PREFIXES.get((old or "").rstrip("?*").upper())
    if not new:
        return None
    ki.set_property(sym, "Reference", new)
    text = f"{old} → {new}"
    if old.upper().startswith("X"):
        return _unsure(text, "right for a crystal, not for a connector")
    return text


def _symbol_body(sym: Node) -> Optional[Box]:
    """Rectangle that holds the drawings, or the inner end of the pins if there is none."""
    lines = _pin_lines(p for _, p in _pins(sym))
    boxes = [geo.shapes_box([n]) for _, u in _units(sym) for n in u
             if head(n) in ("rectangle", "polyline", "circle", "arc") and not _over_a_pin(lines, n)]
    ends = [e for e in (_pin_ends(p) for _, p in _pins(sym)) if e]
    return geo.union(*boxes) or Box.around(e[1] for e in ends)


def _pin_lines(pins: Iterable[Node]) -> List[Box]:
    return [Box.around(e[:2]).grown(0.7) for e in map(_pin_ends, pins) if e]


def _over_a_pin(lines: List[Box], shape: Node) -> bool:
    """Small drawing lying on one of these pins, outside the body."""
    box = geo.shapes_box([shape])
    if box is None or max(box.width, box.height) > 2.0:
        return False
    return any(line.x1 <= box.x1 and box.x2 <= line.x2 and line.y1 <= box.y1
               and box.y2 <= line.y2 for line in lines)


def _text(sym: Node, ctx: _Context) -> Optional[str]:
    if ki.symbol_extends(sym):
        return None                # drawn by its parent
    before = dumps(sym)
    for _, pin in _pins(sym):
        for what in ("name", "number"):
            n = find(pin, what)
            if n is not None:
                _set_font(n, TEXT)
    offset = find(find(sym, "pin_names") or [], "offset")
    if offset is not None and float(offset[1]) != PIN_NAME_OFFSET:
        offset[1] = fmt(PIN_NAME_OFFSET)
    for p in find_all(sym, "property"):
        _set_font(p, TEXT)
        if str(p[1]) in ("Reference", "Value"):
            _set_hidden(p, False)
    body = _symbol_body(sym)
    if body is not None:
        above = [e[0] for e in (_pin_ends(p) for _, p in _pins(sym))
                 if e and round(e[2]) % 360 == 270 and e[0][1] > body.y2]
        x = max(p[0] for p in above) + TEXT if above else body.x1
        for name, y in (("Reference", body.y2 + 3.81), ("Value", body.y2 + TEXT)):
            for p in find_all(sym, "property"):
                if str(p[1]) == name:
                    _set_at(p, x, y)
                    _justify(p, "left")
    return "text of 1.27 mm, reference and value above the body" if dumps(sym) != before else None


def _body(sym: Node, ctx: _Context) -> Optional[str]:
    done = []
    pins = len(_pins(sym))
    for _, unit in _units(sym):
        if _close_rectangle(unit):
            done.append("four lines replaced by a rectangle")
        rects = [n for n in find_all(unit, "rectangle")]
        for r in rects:
            changed = _set_width(r, BODY_LINE)
            box = geo.shapes_box([r])
            if pins > 2 and box and min(box.width, box.height) > 2.54:
                fill = find(r, "fill")
                if fill is None:
                    r.append(["fill", ["type", "background"]])
                    changed = True
                elif str((find(fill, "type") or ["", ""])[1]) != "background":
                    fill[:] = ["fill", ["type", "background"]]
                    changed = True
            if changed:
                done.append("outline of 0.254 mm, background colour")
    return ", ".join(dict.fromkeys(done))


def _close_rectangle(unit: Node) -> bool:
    """Four separate lines that make the outline become one rectangle."""
    sides = []
    for n in find_all(unit, "polyline"):
        pts = geo.points_of(n)
        if len(pts) == 2 and (pts[0][0] == pts[1][0] or pts[0][1] == pts[1][1]):
            box = geo.shapes_box([n])
            if max(box.width, box.height) > 2.54:
                sides.append((n, box))
    if len(sides) != 4:
        return False
    whole = geo.union(*(b for _, b in sides))
    wanted = {(whole.x1, whole.y1, whole.x2, whole.y1), (whole.x1, whole.y2, whole.x2, whole.y2),
              (whole.x1, whole.y1, whole.x1, whole.y2), (whole.x2, whole.y1, whole.x2, whole.y2)}
    if {(b.x1, b.y1, b.x2, b.y2) for _, b in sides} != wanted:
        return False
    place = next(i for i, n in enumerate(unit) if n is sides[0][0])
    unit[place] = ["rectangle", ["start", fmt(whole.x1), fmt(whole.y2)],
                   ["end", fmt(whole.x2), fmt(whole.y1)],
                   ["stroke", ["width", "0"], ["type", "default"]], ["fill", ["type", "none"]]]
    gone = {id(n) for n, _ in sides[1:]}
    unit[:] = [n for n in unit if id(n) not in gone]
    return True


def _arrows(sym: Node, ctx: _Context) -> Optional[str]:
    count = 0
    lines = _pin_lines(p for _, p in _pins(sym))
    for _, unit in _units(sym):
        marks = {id(n) for n in find_all(unit, "polyline") if _over_a_pin(lines, n)}
        unit[:] = [n for n in unit if id(n) not in marks]
        count += len(marks)
    return _unsure(f"{count} small lines removed",
                   "they may show the direction of the pins") if count else None


SYMBOL_RULES: Dict[str, RuleFunction] = {
    "name": _name, "fields": _fields, "prefix": _prefix, "body": _body, "arrows": _arrows,
    "text": _text}


# ---------------------------------------------------------------- merging pins
_NOT_CONNECTED = re.compile(r"(NC|N\.C\.?|DNC|DNU|RES|RSVD?|RESERVED)$", re.I)
_GROUND = re.compile(r"([ADPS]|EP_?)?GND[ADPS]?|VSS[A-Z]?|VEE|EP|EPAD|PAD|THERMAL(_?PAD)?|"
                     r"SHIELD|SH|SHELL", re.I)
_SUPPLY = re.compile(r"[ADPL]?V(DD|CC|IN|BAT|BUS|SYS|S|PP)[A-Z]?|[AP]VIN", re.I)


def _merge_pins(state: State, options, name: str, sym: Node) -> Node:
    """Stack the pins that carry the same signal: one fix per signal. The first pin takes
    the name ``GND[5]``. The others lie under it with texts of size 0 rather than hidden:
    KiCad connects a hidden power pin to the net of its name, without a wire."""
    if not rule_on(options, MERGE):
        return sym
    keys = []
    for suffix, pin in _pins(sym):
        key = _signal(suffix, pin)
        if key and key not in keys:
            keys.append(key)
    for key in keys:
        trial = copy.deepcopy(sym)
        pins = [p for suffix, p in _pins(trial) if _signal(suffix, p) == key]
        if len(pins) < 2:
            continue
        signal = key[1]
        names = list(dict.fromkeys(_pin_text(p, "name") for p in pins))
        fix = Fix(MERGE, "symbol", name, f"{', '.join(names)} (pads "
                  f"{', '.join(_pin_text(p, 'number') for p in pins)}) → {signal}[{len(pins)}]",
                  *_same_signal(signal, len(names) > 1), part=signal)
        state.fixes.append(fix)
        if not state.choices.get(fix.key, fix.sure):
            continue
        _stack(trial, pins, f"{signal}[{len(pins)}]")
        if _connections(trial) != _connections(sym):
            fix.note = "dropped: it would have lost a pin"
            continue
        fix.applied, sym = True, trial
    return sym


def _signal(suffix: str, pin: Node) -> Optional[Tuple[str, str, str]]:
    """Pins with the same result may be merged: unit, name without the number some providers
    add (VSS_1, VSS_2), shape."""
    name = _pin_text(pin, "name")
    base = re.sub(r"_\d+$", "", name) or name
    if _hidden(pin) or _pin_ends(pin) is None or base in ("", "~") or _NOT_CONNECTED.match(base):
        return None
    if str(pin[1]) == "no_connect":
        return None
    return suffix, base, str(pin[2])


def _same_signal(name: str, numbered: bool) -> Tuple[bool, bool, str]:
    """``sure``, ``applied`` and ``note`` of a fix. Two outputs or two inputs of the same name
    may belong to two channels: only grounds and supplies are sure."""
    if _GROUND.fullmatch(name) or _SUPPLY.fullmatch(name):
        return True, False, ""
    return False, False, ("their names differ by a number: " if numbered else "") + \
        "check in the datasheet that these pads are the same signal"


def _stack(sym: Node, pins: List[Node], name: str) -> None:
    """Put ``pins`` at the place of the highest one, which shows the name for all."""
    pins = sorted(pins, key=lambda p: (-_pin_ends(p)[0][1], _pin_ends(p)[0][0]))
    first = pins[0]
    lines = _pin_lines(pins[1:])
    for _, unit in _units(sym):         # the arrows of the pins that move
        unit[:] = [n for n in unit if head(n) != "polyline" or not _over_a_pin(lines, n)]
    for p in pins:
        for what in ("at", "length"):
            new, old = find(first, what), find(p, what)
            if p is not first and new is not None and old is not None:
                old[:] = copy.deepcopy(new)
        _set_font(find(p, "number"), 0)
        if p is first:
            find(p, "name")[1] = QStr(name)
        else:
            _set_font(find(p, "name"), 0)


def _connections(sym: Node) -> List[Tuple[str, ...]]:
    """What merging must keep: every pin, with its unit, number, type and shape."""
    return sorted((unit, _pin_text(p, "number"), str(p[1]), str(p[2])) for unit, p in _pins(sym))


# ===================================================================== footprints
def _is_connector(plan: ImportPlan, name: str, fp: Node) -> bool:
    prefixes = {(ki.get_property(s.node, "Reference") or "").rstrip("?*").upper()
                for s in plan.symbols if s.footprint == name}
    words = " ".join([name] + [str(n[1]) for k in ("descr", "tags") for n in find_all(fp, k)
                               if len(n) > 1]).lower()
    return bool(prefixes & {"J", "P", "CN", "CON", "CONN"}) or "connector" in words


def _margin(fp: Node, ctx: _Context, body: Optional[Box]) -> float:
    """Courtyard margin (F5.3)."""
    name = ki.footprint_name(fp).lower()
    if "bga" in name or "wlcsp" in name:
        return 1.0
    if ctx.connector or re.search(r"crystal|xtal|capae|cp_elec", name):
        return 0.5
    if body is not None and max(body.width, body.height) < 1.5:
        return 0.15
    return 0.25


def _round_pads(fp: Node, ctx: _Context) -> Optional[str]:
    count = 0
    for p in find_all(fp, "pad"):
        size = geo.numbers(find(p, "size"))
        if len(p) < 5 or p[3] != "rect" or not size or min(size) <= 0:
            continue
        p[3] = "roundrect"
        p[:] = [c for c in p if head(c) != "roundrect_rratio"]
        place = next((i for i, c in enumerate(p) if head(c) == "layers"), len(p) - 1)
        p.insert(place + 1, ["roundrect_rratio", fmt(min(PAD_RATIO, PAD_RADIUS / min(size)))])
        count += 1
    return (f"{count} rectangular pad{'s' if count > 1 else ''}, radius of 12.5 % of the short "
            f"side ({fmt(PAD_RADIUS)} mm at most)") if count else None


def _mask(fp: Node, ctx: _Context) -> Optional[str]:
    """One value for the footprint, that the pads follow. A pad defined by the mask (negative
    value) or with a wide opening (a fiducial) keeps its own."""
    def value(node: Node) -> Optional[float]:
        n = geo.numbers(find(node, "solder_mask_margin"))
        return n[0] if n else None

    pads = find_all(fp, "pad")
    special = [p for p in pads if value(p) is not None and not 0 <= value(p) <= MASK_USUAL]
    usual = [p for p in pads if not any(p is s for s in special)]
    old = {value(fp) if value(p) is None else value(p) for p in usual}
    if not usual or old == {MASK}:
        return None
    for p in usual:
        p[:] = [c for c in p if head(c) != "solder_mask_margin"]
    fp[:] = [c for c in fp if head(c) != "solder_mask_margin"]
    place = next((i for i, n in enumerate(fp) if (head(n) or "").startswith("fp_") or head(n) in (
        "attr", "pad", "model", "zone", "group", "embedded_fonts")), len(fp))
    fp.insert(place, ["solder_mask_margin", fmt(MASK)])
    was = ", ".join(fmt(v) for v in sorted(v for v in old if v is not None))
    text = f"{fmt(MASK)} mm around the pads" + (f" (was {was})" if was else "")
    notes = []
    if special:
        notes.append(f"{len(special)} pad(s) keep their own value")
    web = _smallest_gap(geo.pads(fp)) - 2 * MASK
    if web < MASK_WEB - 0.005:
        notes.append(f"{max(web, 0):.2f} mm of solder mask between the closest pads: check what "
                     f"your board manufacturer accepts")
    return _noted(text, "; ".join(notes)) if notes else text


def _smallest_gap(pads: List[geo.Pad]) -> float:
    """Between two pads that do not touch and have different numbers."""
    best, near = math.inf, []
    for p in sorted(pads, key=lambda p: p.box.x1):
        near = [q for q in near if q.box.x2 + best > p.box.x1]
        for q in near:
            gap = math.hypot(max(0.0, p.box.x1 - q.box.x2),
                             max(0.0, p.box.y1 - q.box.y2, q.box.y1 - p.box.y2))
            if gap > 1e-6 and p.number != q.number:
                best = min(best, gap)
        near.append(p)
    return best


def _courtyard(fp: Node, ctx: _Context) -> Optional[str]:
    body = geo.shapes_box(geo.shapes(fp, "F.Fab"))
    around = geo.union(geo.pads_box(fp), body or geo.shapes_box(geo.shapes(fp, "F.SilkS")))
    if around is None:
        return None
    margin = _margin(fp, ctx, body)
    box = around.grown(margin)
    box = Box(*(round(v, 2) for v in (box.x1, box.y1, box.x2, box.y2)))
    old = geo.shapes(fp, "F.CrtYd")
    current = geo.shapes_box(old)
    if current is not None and current.farthest_side(box) <= 0.03:
        return None                    # its line width is left to the next rule
    gone = {id(n) for n in old}
    fp[:] = [n for n in fp if id(n) not in gone]
    _add_shape(fp, ["fp_rect", ["start", fmt(box.x1), fmt(box.y1)],
                    ["end", fmt(box.x2), fmt(box.y2)], *_line(fp, COURTYARD_LINE),
                    ["fill", "no" if _new_format(fp) else "none"], ["layer", QStr("F.CrtYd")]])
    text = (f"{'redrawn' if old else 'added'}, {fmt(box.width)} × {fmt(box.height)} mm "
            f"(margin {fmt(margin)} mm)")
    if body is None:
        return _unsure(text, "the footprint does not give the size of the body")
    if any(p.shape == "custom" for p in geo.pads(fp)):
        return _unsure(text, "the footprint has pads of a special shape")
    return text


def _lines(fp: Node, ctx: _Context) -> Optional[str]:
    done = []
    for layer, label, width in (("F.SilkS", "silkscreen", SILK_LINE),
                                ("F.Fab", "fabrication", FAB_LINE),
                                ("F.CrtYd", "courtyard", COURTYARD_LINE)):
        n = 0
        for shape in geo.shapes(fp, layer):
            box = geo.shapes_box([shape])
            if box is None or max(box.width, box.height) < DOT or _filled(shape):
                continue
            n += _set_width(shape, width)
        if n:
            done.append(f"{label} {fmt(width)} mm")
    return ", ".join(done)


def _filled(shape: Node) -> bool:
    fill = find(shape, "fill")
    return fill is not None and len(fill) > 1 and str(fill[1]) not in ("none", "no")


def _fp_text(fp: Node, ctx: _Context) -> Optional[str]:
    before = dumps(fp)
    pads, body = geo.pads_box(fp), geo.shapes_box(geo.shapes(fp, "F.Fab"))
    whole = geo.union(pads, body, geo.shapes_box(geo.shapes(fp, "F.CrtYd")))
    if whole is None:
        return None
    x = round(whole.center[0], 2)
    for kind, y, layer, value in (
            ("reference", whole.y1 - FP_TEXT, "F.SilkS", "REF**"),
            ("value", whole.y2 + FP_TEXT, "F.Fab", ki.footprint_name(fp))):
        t = _footprint_text(fp, kind)
        if t is None:
            t = ["fp_text", kind, QStr(value), ["at", "0", "0"], ["layer", QStr(layer)],
                 ["effects"]]
            _add_shape(fp, t)
        _write_text(t, value, x, round(y, 2), 0, layer, FP_TEXT)
    inside = body or pads
    if inside is not None:
        long_side, turned = max(inside.width, inside.height), inside.height > inside.width * 1.2
        size = round(min(FP_TEXT, max(0.5, long_side / 4)), 2)
        copies = [t for t in find_all(fp, "fp_text") if str(t[1]) == "user"
                  and str(t[2]) in ("%R", "${REFERENCE}") and geo.layer_of(t) == "F.Fab"]
        if not copies:
            copies = [["fp_text", "user", QStr("${REFERENCE}"), ["at", "0", "0"],
                       ["layer", QStr("F.Fab")], ["effects"]]]
            _add_shape(fp, copies[0])
        cx, cy = inside.center
        _write_text(copies[0], "${REFERENCE}", round(cx, 2), round(cy, 2), 90 if turned else 0,
                    "F.Fab", size)
    return ("reference above, value under the part, reference copied on the fabrication layer"
            if dumps(fp) != before else None)


FOOTPRINT_RULES: Dict[str, RuleFunction] = {
    "round_pads": _round_pads, "mask": _mask, "courtyard": _courtyard, "lines": _lines,
    "fp_text": _fp_text}


# ===================================================================== 3D model
def model_shape(plan: ImportPlan, item: FootprintItem):
    """Solids of the 3D file of a footprint, read once. None if there is no file, or if it
    cannot be read (the reason is then in the notes of the plan)."""
    if item.model is None:
        return None
    state = plan.standard = plan.standard or State()
    if id(item) not in state.solids:
        try:
            state.solids[id(item)] = read_solids(item.model)
        except (StepError, OSError, ValueError, IndexError, KeyError, TypeError,
                RecursionError) as e:
            state.solids[id(item)] = str(e) or type(e).__name__
    shape = state.solids[id(item)]
    return None if isinstance(shape, str) else shape


def model_placement(fp: Node) -> Optional[placement.Placement]:
    """How the footprint places its first 3D model. None if the model is scaled."""
    models = ki.footprint_models(fp)
    if not models:
        return placement.Placement()

    def triple(name, missing):
        n = geo.numbers(find(find(models[0], name) or [], "xyz"))
        return tuple(n) if len(n) == 3 else missing

    if triple("scale", (1.0, 1.0, 1.0)) != (1.0, 1.0, 1.0):
        return None
    inches = triple("at", (0.0, 0.0, 0.0))         # old format
    offset = triple("offset", tuple(round(v * 25.4, 4) for v in inches))
    return placement.Placement(offset, triple("rotate", (0.0, 0.0, 0.0)))


def _place_model(plan: ImportPlan, state: State, options, item: FootprintItem, name: str,
                 fp: Node) -> Node:
    if item.model is None or not rule_on(options, "model"):
        return fp
    solids = model_shape(plan, item)
    if solids is None:
        state.notes.append(f"{item.model.name}: position not checked "
                           f"({state.solids[id(item)]})")
        return fp
    current = model_placement(fp)
    if current is None:
        state.notes.append(f"{item.model.name}: position not checked (the model is scaled)")
        return fp
    if id(item) not in state.verdicts:         # slow: the pads and the model never change
        state.verdicts[id(item)] = placement.check(
            solids, geo.pads(fp), geo.shapes_box(geo.shapes(fp, "F.Fab")), current)
    verdict = state.verdicts[id(item)]
    if verdict.placement is None:
        state.notes.append(f"{item.model.name}: " + (
            verdict.note or f"well placed, {verdict.current:.0%} of the pads have a contact"))
        return fp
    fix = Fix("model", "model", name,
              f"{verdict.placement} (pads with a contact: {verdict.current:.0%} → "
              f"{verdict.best:.0%})", verdict.sure, note=verdict.note)
    state.fixes.append(fix)
    if state.choices.get(fix.key, fix.sure):
        fix.applied = True
        ki.place_model(fp, item.model.name, verdict.placement.offset, verdict.placement.rotate)
    return fp


# ===================================================================== writing in the tree
def _set_at(node: Node, x: float, y: float, angle: float = 0) -> None:
    at = ["at", fmt(x), fmt(y), fmt(angle)]
    old = find(node, "at")
    if old is None:
        node.insert(3, at)
    else:
        old[:] = at


def _effects(node: Node) -> Node:
    e = find(node, "effects")
    if e is None:
        e = ["effects"]
        node.append(e)
    return e


def _set_font(node: Node, size: float, thickness: Optional[float] = None) -> None:
    font = ["font", ["size", fmt(size), fmt(size)]]
    if thickness is not None:
        font.append(["thickness", fmt(thickness)])
    e = _effects(node)
    old = find(e, "font")
    if old is None:
        e.insert(1, font)
    elif [float(v) for v in (find(old, "size") or [])[1:]] != [size, size] or len(old) != len(font):
        old[:] = font


def _justify(node: Node, *how: str) -> None:
    e = _effects(node)
    old = find(e, "justify")
    if old is not None:
        e.remove(old)
    if how:
        e.insert(2, ["justify", *how])


def _hidden(node: Node) -> bool:
    for n in (node, find(node, "effects") or []):
        if any(not isinstance(c, (list, QStr)) and c == "hide" for c in n):
            return True
        h = find(n, "hide")
        if h is not None:
            return len(h) < 2 or str(h[1]) != "no"
    return False


def _set_hidden(node: Node, on: bool) -> None:
    if _hidden(node) == on:
        return
    for n in (node, _effects(node)):
        n[:] = [c for c in n if head(c) != "hide"
                and (isinstance(c, (list, QStr)) or c != "hide")]
    if on:
        _effects(node).append(["hide", "yes"])


def _set_width(shape: Node, width: float) -> bool:
    """Set the line width of a drawing; False if it had that width."""
    stroke = find(shape, "stroke")
    old = find(stroke if stroke is not None else shape, "width")
    if old is None:
        (stroke if stroke is not None else shape).append(["width", fmt(width)])
        return True
    if len(old) > 1 and abs(float(old[1]) - width) < 1e-6:
        return False
    old[:] = ["width", fmt(width)]
    return True


def _new_format(fp: Node) -> bool:
    return any(find(n, "stroke") is not None for n in fp if isinstance(n, list)
               and head(n) in geo.FP_SHAPES) or any(
        str(p[1]) == "Reference" for p in find_all(fp, "property"))


def _line(fp: Node, width: float) -> List[Node]:
    if _new_format(fp):
        return [["stroke", ["width", fmt(width)], ["type", "solid"]]]
    return [["width", fmt(width)]]


def _add_shape(fp: Node, shape: Node) -> None:
    """Insert a drawing before the pads and the 3D models."""
    place = next((i for i, n in enumerate(fp) if head(n) in ("pad", "model", "embedded_fonts")),
                 len(fp))
    fp.insert(place, shape)


def _footprint_text(fp: Node, kind: str) -> Optional[Node]:
    for t in find_all(fp, "property"):
        if str(t[1]).lower() == kind:
            return t
    return next((t for t in find_all(fp, "fp_text") if str(t[1]) == kind), None)


def _write_text(node: Node, value: str, x: float, y: float, angle: float, layer: str,
                size: float) -> None:
    node[2] = QStr(value)
    _set_at(node, x, y, angle)
    old = find(node, "layer")
    if old is None:
        node.insert(4, ["layer", QStr(layer)])
    else:
        old[:] = ["layer", QStr(layer)]
    _set_font(node, size, round(size * FP_TEXT_LINE, 3))
    _justify(node)
    _set_hidden(node, False)

