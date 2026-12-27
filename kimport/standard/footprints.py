"""The rules on footprints, in ``FOOTPRINT_RULES``."""

from __future__ import annotations

import math
import re
from typing import Dict, List, Optional

from kimport.importing.plan import ImportPlan
from kimport.kicad import geometry as geo
from kimport.kicad import items as ki
from kimport.kicad.geometry import Box, fmt
from kimport.kicad.sexpr import Node, QStr, dumps, find, find_all, head
from kimport.standard.drawing import (add_shape, footprint_text, line_style, new_format, set_width,
                                      write_text)
from kimport.standard.fixes import Context, RuleFunction, noted, original_symbols, unsure
from kimport.standard.silkscreen import is_mark, silkscreen

DOT = 0.5                   # footprints: smaller drawings are marks, left as they are
MASK_USUAL = 0.2            # beyond this (or below 0), a pad has its own value for a reason
MASK_WEB = 0.1              # thinner solder mask between two pads may not hold


def is_connector(plan: ImportPlan, name: str, fp: Node) -> bool:
    prefixes = {(ki.get_property(s, "Reference") or "").rstrip("?*").upper()
                for s in original_symbols(plan, name)}
    words = " ".join([name] + [str(n[1]) for k in ("descr", "tags") for n in find_all(fp, k)
                               if len(n) > 1]).lower()
    return bool(prefixes & {"J", "P", "CN", "CON", "CONN"}) or "connector" in words


def _margin(fp: Node, ctx: Context, body: Optional[Box]) -> float:
    """Courtyard margin (F5.3)."""
    name = ki.footprint_name(fp).lower()
    if "bga" in name or "wlcsp" in name:
        return ctx.options["courtyard_bga"]
    if ctx.connector or re.search(r"crystal|xtal|capae|cp_elec", name):
        return ctx.options["courtyard_connector"]
    if body is not None and max(body.width, body.height) < 1.5:
        return ctx.options["courtyard_small"]
    return ctx.options["courtyard_margin"]


def _round_pads(fp: Node, ctx: Context) -> Optional[str]:
    count, ratio, radius = 0, ctx.options["pad_ratio"] / 100, ctx.options["pad_radius"]
    if not ratio or not radius:
        return None
    for p in find_all(fp, "pad"):
        size = geo.numbers(find(p, "size"))
        if len(p) < 5 or p[3] != "rect" or not size or min(size) <= 0:
            continue
        p[3] = "roundrect"
        p[:] = [c for c in p if head(c) != "roundrect_rratio"]
        place = next((i for i, c in enumerate(p) if head(c) == "layers"), len(p) - 1)
        p.insert(place + 1, ["roundrect_rratio", fmt(min(ratio, radius / min(size)))])
        count += 1
    return (f"{count} rectangular pad{'s' if count > 1 else ''}, radius of {fmt(100 * ratio)} % "
            f"of the short side ({fmt(radius)} mm at most)") if count else None


def _mask(fp: Node, ctx: Context) -> Optional[str]:
    """One value for the footprint, that the pads follow (0: the one of the board).
    A pad defined by the mask (negative value) or with a wide opening (a fiducial) keeps its
    own."""
    margin = ctx.options["mask_margin"]

    def value(node: Node) -> Optional[float]:
        n = geo.numbers(find(node, "solder_mask_margin"))
        return n[0] if n else None

    pads = find_all(fp, "pad")
    special = [p for p in pads if value(p) is not None and not 0 <= value(p) <= MASK_USUAL]
    usual = [p for p in pads if not any(p is s for s in special)]
    old = {value(fp) if value(p) is None else value(p) for p in usual}
    if not usual or old <= ({margin} if margin else {None, 0.0}):
        return None
    for p in usual:
        p[:] = [c for c in p if head(c) != "solder_mask_margin"]
    fp[:] = [c for c in fp if head(c) != "solder_mask_margin"]
    place = next((i for i, n in enumerate(fp) if (head(n) or "").startswith("fp_") or head(n) in (
        "attr", "pad", "model", "zone", "group", "embedded_fonts")), len(fp))
    if margin:
        fp.insert(place, ["solder_mask_margin", fmt(margin)])
    was = ", ".join(fmt(v) for v in sorted(v for v in old if v is not None))
    text = (f"{fmt(margin)} mm around the pads" if margin else "value of the board") + (
        f" (was {was})" if was else "")
    notes = []
    if special:
        notes.append(f"{len(special)} pad(s) keep their own value")
    web = _smallest_gap(geo.pads(fp)) - 2 * margin
    if margin and web < MASK_WEB - 0.005:
        notes.append(f"{max(web, 0):.2f} mm of solder mask between the closest pads: check what "
                     f"your board manufacturer accepts")
    return noted(text, "; ".join(notes)) if notes else text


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


def _courtyard(fp: Node, ctx: Context) -> Optional[str]:
    body = geo.body_box(fp)
    around = geo.union(geo.pads_box(fp), body or geo.body_box(fp, "F.SilkS"))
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
    add_shape(fp, ["fp_rect", ["start", fmt(box.x1), fmt(box.y1)],
                    ["end", fmt(box.x2), fmt(box.y2)], *line_style(fp, ctx.options["courtyard_line"]),
                    ["fill", "no" if new_format(fp) else "none"], ["layer", QStr("F.CrtYd")]])
    text = (f"{'redrawn' if old else 'added'}, {fmt(box.width)} × {fmt(box.height)} mm "
            f"(margin {fmt(margin)} mm)")
    if body is None:
        return unsure(text, "the footprint does not give the size of the body")
    if any(p.shape == "custom" for p in geo.pads(fp)):
        return unsure(text, "the footprint has pads of a special shape")
    return text


def _lines(fp: Node, ctx: Context) -> Optional[str]:
    done = []
    for layer, label, width in (("F.SilkS", "silkscreen", ctx.options["silk_line"]),
                                ("F.Fab", "fabrication", ctx.options["fab_line"]),
                                ("F.CrtYd", "courtyard", ctx.options["courtyard_line"])):
        n = 0
        for shape in geo.shapes(fp, layer):
            box = geo.shapes_box([shape])
            if box is None or max(box.width, box.height) < DOT or _filled(shape) or (
                    layer == "F.SilkS" and is_mark(shape)):
                continue
            n += set_width(shape, width)
        if n:
            done.append(f"{label} {fmt(width)} mm")
    return ", ".join(done)


def _filled(shape: Node) -> bool:
    fill = find(shape, "fill")
    return fill is not None and len(fill) > 1 and str(fill[1]) not in ("none", "no")


def _fp_text(fp: Node, ctx: Context) -> Optional[str]:
    height, thickness = ctx.options["fp_text_size"], ctx.options["fp_text_line"]
    before = dumps(fp)
    pads, body = geo.pads_box(fp), geo.body_box(fp)
    whole = geo.union(pads, body, geo.shapes_box(geo.shapes(fp, "F.CrtYd")))
    if whole is None:
        return None
    x = round(whole.center[0], 2)
    for kind, y, layer, value in (
            ("reference", whole.y1 - height, "F.SilkS", "REF**"),
            ("value", whole.y2 + height, "F.Fab", ki.footprint_name(fp))):
        t = footprint_text(fp, kind)
        if t is None:
            t = ["fp_text", kind, QStr(value), ["at", "0", "0"], ["layer", QStr(layer)],
                 ["effects"]]
            add_shape(fp, t)
        write_text(t, value, x, round(y, 2), 0, layer, height, thickness)
    inside = body or pads
    if inside is not None:
        long_side, turned = max(inside.width, inside.height), inside.height > inside.width * 1.2
        size = round(min(height, max(0.5, long_side / 4)), 2)
        copies = [t for t in find_all(fp, "fp_text") if str(t[1]) == "user"
                  and str(t[2]) in ("%R", "${REFERENCE}") and geo.layer_of(t) == "F.Fab"]
        if not copies:
            copies = [["fp_text", "user", QStr("${REFERENCE}"), ["at", "0", "0"],
                       ["layer", QStr("F.Fab")], ["effects"]]]
            add_shape(fp, copies[0])
        cx, cy = inside.center
        write_text(copies[0], "${REFERENCE}", round(cx, 2), round(cy, 2), 90 if turned else 0,
                    "F.Fab", size, thickness * size / height)
    return ("reference above, value under the part, reference copied on the fabrication layer"
            if dumps(fp) != before else None)


FOOTPRINT_RULES: Dict[str, RuleFunction] = {
    "round_pads": _round_pads, "mask": _mask, "courtyard": _courtyard,
    "silkscreen": silkscreen, "lines": _lines, "fp_text": _fp_text}
