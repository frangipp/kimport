"""The rules on symbols, in ``SYMBOL_RULES``."""

from __future__ import annotations

import math
import re
from typing import Dict, Optional, Tuple

from kimport.kicad import geometry as geo
from kimport.kicad import items as ki
from kimport.kicad.geometry import Box, fmt
from kimport.kicad.sexpr import Node, QStr, dumps, find, find_all, head
from kimport.standard.drawing import is_hidden, justify, set_at, set_font, set_hidden, set_width
from kimport.standard.fixes import Context, RuleFunction, unsure
from kimport.standard.pins import (over_a_pin, pad_numbers, pin_direction, pin_ends, pin_lines,
                                   pins_of, units_of)
from kimport.standard.rules import KEEP_REFERENCES, MERGE

GRID = 1.27                 # symbols: pins must end on it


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


def _name(sym: Node, ctx: Context) -> Optional[str]:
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
        return unsure(text, "the part number is very different from the name")
    return text


def _fields(sym: Node, ctx: Context) -> Optional[str]:
    keep = ctx.options[KEEP_REFERENCES]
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
            set_at(p, 0, 0)
            moved += 1
        if not is_hidden(p):
            set_hidden(p, True)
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


def _prefix(sym: Node, ctx: Context) -> Optional[str]:
    old = ki.get_property(sym, "Reference")
    new = _PREFIXES.get((old or "").rstrip("?*").upper())
    if not new:
        return None
    ki.set_property(sym, "Reference", new)
    text = f"{old} → {new}"
    if old.upper().startswith("X"):
        return unsure(text, "right for a crystal, not for a connector")
    return text


def _symbol_body(sym: Node) -> Optional[Box]:
    """Rectangle that holds the drawings, or the inner end of the pins if there is none."""
    lines = pin_lines(p for _, p in pins_of(sym))
    boxes = [geo.shapes_box([n]) for _, u in units_of(sym) for n in u
             if head(n) in ("rectangle", "polyline", "circle", "arc") and not over_a_pin(lines, n)]
    ends = [e for e in (pin_ends(p) for _, p in pins_of(sym)) if e]
    return geo.union(*boxes) or Box.around(e[1] for e in ends)


def _pin_length(sym: Node, ctx: Context) -> Optional[str]:
    """The end on the body stays where it is, the connection point moves."""
    pins = [p for _, p in pins_of(sym) if not is_hidden(p) and pin_ends(p)]
    length = ctx.options["pin_length"]
    if ctx.options["pin_length_auto"]:
        longest = max((len(n) for p in pins for n in pad_numbers(p)), default=0)
        length = max(length, min(7.62, length + 1.27 * (longest - 2)))
        if len(pins) <= 2:             # the convention lets simple parts have shorter pins
            return None
    before, off_grid = set(), 0
    for p in pins:
        outer, inner, angle = pin_ends(p)
        old = math.dist(outer, inner)
        if abs(old - length) < 1e-4:
            continue
        before.add(round(old, 3))
        dx, dy = pin_direction(angle)
        new = inner[0] - dx * length, inner[1] - dy * length
        off_grid += _on_grid(outer) and not _on_grid(new)
        set_at(p, *new, angle)
        old_length = find(p, "length")
        if old_length is None:
            p.insert(4, ["length", fmt(length)])
        else:
            old_length[:] = ["length", fmt(length)]
    if not before:
        return None
    text = (f"{fmt(length)} mm, {length / 0.0254:.0f} mils "
            f"(was {', '.join(fmt(v) for v in sorted(before))})")
    return unsure(text, f"{off_grid} pin(s) would leave the 1.27 mm grid") if off_grid else text


def _on_grid(point: Tuple[float, float]) -> bool:
    return all(abs(v / GRID - round(v / GRID)) < 1e-3 for v in point)


def _text(sym: Node, ctx: Context) -> Optional[str]:
    if ki.symbol_extends(sym):
        return None                # drawn by its parent
    size, gap = ctx.options["text_size"], ctx.options["pin_name_offset"]
    hide = ctx.options[MERGE] and ctx.options["stack_hide"]
    before = dumps(sym)
    for _, pin in pins_of(sym):
        for what in ("name", "number"):
            n = find(pin, what)
            if n is not None:
                stacked = what == "number" and len(pad_numbers(pin)) > 1
                set_font(n, 0 if hide and stacked else size)
    offset = find(find(sym, "pin_names") or [], "offset")
    if offset is not None and float(offset[1]) != gap:
        offset[1] = fmt(gap)
    for p in find_all(sym, "property"):
        set_font(p, size)
        if str(p[1]) in ("Reference", "Value"):
            set_hidden(p, False)
    body = _symbol_body(sym)
    if body is not None:
        above = [e[0] for e in (pin_ends(p) for _, p in pins_of(sym))
                 if e and round(e[2]) % 360 == 270 and e[0][1] > body.y2]
        x = max(p[0] for p in above) + size if above else body.x1
        for name, y in (("Reference", body.y2 + 3 * size), ("Value", body.y2 + size)):
            for p in find_all(sym, "property"):
                if str(p[1]) == name:
                    set_at(p, x, y)
                    justify(p, "left")
    return (f"text of {fmt(size)} mm, reference and value above the body"
            if dumps(sym) != before else None)


def _body(sym: Node, ctx: Context) -> Optional[str]:
    done, line = [], ctx.options["body_line"]
    pins = len(pins_of(sym))
    for _, unit in units_of(sym):
        if _close_rectangle(unit):
            done.append("four lines replaced by a rectangle")
        rects = [n for n in find_all(unit, "rectangle")]
        for r in rects:
            changed = set_width(r, line)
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
                done.append(f"outline of {fmt(line)} mm, background colour")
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


def _arrows(sym: Node, ctx: Context) -> Optional[str]:
    count = 0
    lines = pin_lines(p for _, p in pins_of(sym))
    for _, unit in units_of(sym):
        marks = {id(n) for n in find_all(unit, "polyline") if over_a_pin(lines, n)}
        unit[:] = [n for n in unit if id(n) not in marks]
        count += len(marks)
    return f"{count} small lines removed" if count else None


SYMBOL_RULES: Dict[str, RuleFunction] = {
    "name": _name, "fields": _fields, "prefix": _prefix, "body": _body, "arrows": _arrows,
    "pins": _pin_length, "text": _text}
