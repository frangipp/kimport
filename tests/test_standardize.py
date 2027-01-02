"""The Standardize step: rules on symbols and footprints, 3D model placement."""

import copy
import math
from pathlib import Path

import pytest

import fixtures as fx
from kimport.importing.plan import FootprintItem, ImportPlan, SymbolItem
from kimport.importing.sources import SourceInfo
from kimport.kicad import geometry as geo
from kimport.kicad import items as ki
from kimport.kicad.pins import pin_ends, pin_text, pins_of
from kimport.kicad.sexpr import dumps, find, find_all, parse
from kimport.standard import engine as st
from kimport.standard import outline
from kimport.standard.placement import Placement, check
from kimport.standard.silkscreen import is_mark
from kimport.standard.rules import (BUILT_IN, DOT, KEEP_REFERENCES, KIMPORT, KLC, MERGE, NO_MARK,
                                    RULES, TRIANGLE, UNEVEN, clean)
from kimport.standard.step_model import StepError, apply, read_solids


def _prop(name, value):
    return f'(property "{name}" "{value}" (at 5 -300 0) (effects (font (size 1.27 1.27)) (hide yes)))'


def _symbol(name="PART_1", extra="", **changes):
    text = fx.sym(name, "FP", extra_props=extra)
    for old, new in changes.get("replace", ()):
        assert old in text
        text = text.replace(old, new)
    (node,) = ki.top_symbols(parse(text))
    return node


def _plan(symbols=(), footprints=()):
    plan = ImportPlan(Path("a.zip"), "PART", SourceInfo())
    plan.symbols = [SymbolItem(ki.symbol_name(n), n, footprint="FP") for n in symbols]
    plan.footprints = [FootprintItem(ki.footprint_name(n), n) for n in footprints]
    return plan


def _fixes(plan, options=None):
    return {f.rule: f for f in st.standardize(plan, options or {}).fixes}


# --------------------------------------------------------------- symbols
def test_symbol_takes_the_part_number_and_loses_the_other_fields():
    plan = _plan([_symbol("PART_1", _prop("MPN", "PART-1") + _prop("Height", "0.8")
                          + _prop("DESCRIPTION", "A part") + _prop("Mouser Part Number", "595"))])
    _fixes(plan)
    (s,) = plan.symbols
    assert s.name == "PART-1" and ki.symbol_name(s.node) == "PART-1"
    assert [str(u[1]) for u in find_all(s.node, "symbol")] == ["PART-1_0_1", "PART-1_1_1"]
    props = ki.properties(s.node)
    assert set(props) == {"Reference", "Value", "Footprint", "Datasheet", "Description"}
    assert props["Value"] == "PART-1" and props["Description"] == "A part"


def test_order_references_are_kept_on_request_with_uniform_names():
    extra = (_prop("Manufacturer_Name", "TI") + _prop("Manufacturer_Part_Number", "PART_1")
             + _prop("Mouser Part Number", "595-X") + _prop("Mouser Price/Stock", "https://x")
             + _prop("Arrow Part Number", ""))
    plan = _plan([_symbol(extra=extra)])
    _fixes(plan, {KEEP_REFERENCES: True})
    props = ki.properties(plan.symbols[0].node)
    assert (props["Manufacturer"], props["MPN"], props["Mouser Part Number"]) == (
        "TI", "PART_1", "595-X")
    assert not {"Mouser Price/Stock", "Arrow Part Number", "Manufacturer_Name"} & set(props)


def test_simulation_fields_are_kept():
    plan = _plan([_symbol(extra=_prop("Sim.Device", "SPICE"))])
    _fixes(plan)
    assert ki.get_property(plan.symbols[0].node, "Sim.Device") == "SPICE"


def test_a_very_different_part_number_waits_for_the_user():
    plan = _plan([_symbol("OPAMP", _prop("MPN", "LM358"))])
    fix = _fixes(plan)["name"]
    assert not fix.sure and not fix.applied and plan.symbols[0].name == "OPAMP"
    plan.standard.choices[fix.key] = True
    assert _fixes(plan)["name"].applied and plan.symbols[0].name == "LM358"


def test_derived_symbols_follow_the_new_name_of_their_parent():
    child = parse('(symbol "PART_1B" (extends "PART_1") (property "Reference" "U" (at 0 0 0)) '
                  '(property "Value" "PART_1B" (at 0 0 0)))')
    plan = _plan([_symbol("PART_1", _prop("MPN", "PART-1")), child])
    _fixes(plan)
    assert ki.symbol_extends(plan.symbols[1].node) == "PART-1"


@pytest.mark.parametrize("old,new,sure", [("IC", "U", True), ("P", "J", True), ("X", "Y", False)])
def test_reference_prefix(old, new, sure):
    plan = _plan([_symbol(replace=[('"Reference" "U"', f'"Reference" "{old}"')])])
    fix = _fixes(plan)["prefix"]
    assert fix.applied == sure and fix.text == f"{old} → {new}"
    assert ki.get_property(plan.symbols[0].node, "Reference") == (new if sure else old)


def test_four_lines_become_a_filled_rectangle_and_arrows_can_go():
    line = "(polyline (pts (xy {} {}) (xy {} {})) (stroke (width 0.127)) (fill (type none)))"
    sides = [(-5.08, 5.08, 5.08, 5.08), (5.08, 5.08, 5.08, -5.08), (5.08, -5.08, -5.08, -5.08),
             (-5.08, -5.08, -5.08, 5.08)]
    arrow = (-6, 2.54, -7, 3.0)
    text = fx.sym("PART_1")
    a, b = text.index("(rectangle"), text.index('(symbol "PART_1_1_1"')
    text = text[:a] + "".join(line.format(*s) for s in sides + [arrow]) + ")" + text[b:]
    plan = _plan(ki.top_symbols(parse(text)))
    fixes = _fixes(plan)
    unit = find_all(plan.symbols[0].node, "symbol")[0]
    (rect,) = find_all(unit, "rectangle")
    assert geo.shapes_box([rect]) == geo.Box(-5.08, -5.08, 5.08, 5.08)
    assert find(find(rect, "fill"), "type")[1] == "background"
    assert fixes["arrows"].applied and not find_all(unit, "polyline")
    plan.standard.choices[fixes["arrows"].key] = False
    _fixes(plan)
    assert len(find_all(find_all(plan.symbols[0].node, "symbol")[0], "polyline")) == 1


# --------------------------------------------------------------- footprints
def _old_footprint(extra=""):
    """The way SamacSys writes a footprint, without version."""
    return parse(f'''(module "FP" (layer F.Cu) (descr "x") (attr smd)
      (fp_text reference IC** (at 0 0) (layer F.SilkS)
        (effects (font (size 1.27 1.27) (thickness 0.254))))
      (fp_text user %R (at 0 0) (layer F.Fab) (effects (font (size 1.27 1.27) (thickness 0.254))))
      (fp_text value "FP" (at 0 0) (layer F.SilkS) hide
        (effects (font (size 1.27 1.27) (thickness 0.254))))
      (fp_line (start -1 -1) (end 1 -1) (layer F.Fab) (width 0.2))
      (fp_line (start 1 1) (end -1 1) (layer F.Fab) (width 0.2))
      (fp_line (start -1 -2) (end 1 -2) (layer F.SilkS) (width 0.2))
      (fp_circle (center -2 -1) (end -2 -0.9) (layer F.SilkS) (width 0.2)) {extra}
      (pad 1 smd rect (at -1.5 0 90) (size 0.6 1.0) (layers F.Cu F.Paste F.Mask))
      (pad 2 smd rect (at 1.5 0 90) (size 0.6 1.0) (layers F.Cu F.Paste F.Mask)))''')


def test_footprint_courtyard_lines_and_texts():
    fp = _old_footprint('(fp_line (start -9 -9) (end 9 9) (layer F.CrtYd) (width 0.05))')
    pads = [dumps(p) for p in find_all(fp, "pad")]
    plan = _plan(footprints=[fp])
    options = {"round_pads": False}
    assert all(f.applied for f in _fixes(plan, options).values())
    node = plan.footprints[0].node
    assert geo.shapes_box(geo.shapes(node, "F.CrtYd")) == geo.Box(-2.25, -1.25, 2.25, 1.25)
    assert [dumps(p) for p in find_all(node, "pad")] == pads
    line, dot = geo.shapes(node, "F.SilkS")
    assert find(line, "width")[1] == "0.12" and find(dot, "width")[1] == "0.2"   # a dot stays
    texts = {(str(t[1]), str(t[2])): t for t in find_all(node, "fp_text")}
    assert set(texts) == {("reference", "REF**"), ("value", "FP"), ("user", "${REFERENCE}")}
    value = texts["value", "FP"]
    assert "hide" not in value and geo.layer_of(value) == "F.Fab"
    assert geo.numbers(find(value, "at"))[1] > 1.25 > 0 > geo.numbers(
        find(texts["reference", "REF**"], "at"))[1]


# --------------------------------------------------------------- silkscreen
PAD = '(pad "{}" smd rect (at {} {}) (size {} {}) (layers "F.Cu" "F.Mask" "F.Paste"))'
SOIC = [PAD.format(n, x, y, 1.95, 0.6) for n, x, y in (
    (1, -2.475, -1.905), (2, -2.475, -0.635), (3, -2.475, 0.635), (4, -2.475, 1.905),
    (5, 2.475, 1.905), (6, 2.475, 0.635), (7, 2.475, -0.635), (8, 2.475, -1.905))]


LONG = (1.95, 3.2)                             # a case with room for a mark above pad 1


def _drawn(pads, case=(1.95, 2.45), silk="", fab="", name="FP"):
    """A footprint with a rectangular case. ``silk``: what the provider drew."""
    line = '(stroke (width 0.1) (type solid))'
    return parse(f'''(footprint "{name}" (version 20241229) (generator "x") (layer "F.Cu")
      {f'(fp_rect (start -{case[0]} -{case[1]}) (end {case[0]} {case[1]}) {line} (fill no)'
         ' (layer "F.Fab"))' if case else ""} {fab}
      {silk.replace("LINE", line + ' (layer "F.SilkS")')} {" ".join(pads)})''')


def _two(name="FP", silk="", y=1.0, pads=(1, 2)):
    return _drawn([PAD.format(pads[0], -2, 0, 1, y), PAD.format(pads[1], 2, 0, 1, y)],
                  (1.6, 1.3), silk, name=name)


def _silk(plan, options=None):
    """The fix of the silkscreen, the lines and the mark."""
    fix = _fixes(plan, {"silkscreen": True, **(options or {}),
                         "round_pads": False}).get("silkscreen")
    drawings = geo.shapes(plan.footprints[0].node, "F.SilkS")
    marks = [n for n in drawings if is_mark(n) or str(n[0]) == "fp_circle"]
    return fix, [n for n in drawings if n not in marks], marks


def _away(node, pads):
    """Smallest distance between a drawing and the pads."""
    points = [p for a, b in outline.lines_of(node) for i in range(101)
              for p in [(a[0] + (b[0] - a[0]) * i / 100, a[1] + (b[1] - a[1]) * i / 100)]]
    return min(outline.to_box(p, pad.box) for p in points for pad in pads)


def test_the_silkscreen_follows_the_case_and_shows_pin_1():
    plan = _plan(footprints=[_drawn(SOIC, LONG, "(fp_line (start -9 -9) (end 9 9) LINE)")])
    fix, lines, (mark,) = _silk(plan)
    assert fix.applied and fix.sure and not fix.note
    node = plan.footprints[0].node
    pads = geo.pads(node)
    assert geo.shapes_box(lines).farthest_side(geo.Box(-2.06, -3.31, 2.06, 3.31)) < 1e-6
    assert all(_away(n, pads) > 0.2 for n in lines) and _away(mark, pads) >= 0.249
    corner, a, b = geo.points_of(mark)             # its right angle points to the centre
    assert corner == pytest.approx((a[0] + 0.4, a[1]))
    assert corner == pytest.approx((b[0], b[1] + 0.4))
    assert str(find(mark, "fill")[1]) == "no"
    assert geo.numbers(find(find(mark, "stroke"), "width")) == [0.1]
    box, courtyard = geo.shapes_box([mark]), geo.shapes_box(geo.shapes(node, "F.CrtYd"))
    assert geo.union(box.grown(0.05), courtyard) == courtyard
    assert box.y2 < pads[0].box.y1 and pads[0].box.x1 < box.center[0] < pads[0].box.x2
    assert box.x2 < -1.95                          # beside the case, not under it
    again = _plan(footprints=[node])
    assert "silkscreen" not in _fixes(again, {"silkscreen": True})       # nothing left to do


def test_the_mark_can_be_chosen():
    made = {}
    for kind in (TRIANGLE, DOT, UNEVEN, NO_MARK):
        plan = _plan(footprints=[_drawn(SOIC, LONG if kind in (TRIANGLE, DOT) else (1.95, 2.45))])
        made[kind] = _silk(plan, {"silk_mark": kind, "silk_mark_size": 0.3})
    assert str(made[TRIANGLE][2][0][0]) == "fp_poly" and str(made[DOT][2][0][0]) == "fp_circle"
    assert geo.shapes_box(made[DOT][2]).width == pytest.approx(0.3)
    fix, lines, marks = made[UNEVEN]
    assert not marks and "a longer line shows pad 1" in fix.text
    box = geo.shapes_box(lines)
    assert box.x1 < -3 and box.x2 == pytest.approx(2.06)          # over pad 1 only
    assert not made[NO_MARK][2] and geo.shapes_box(made[NO_MARK][1]).x1 == pytest.approx(-2.06)


def test_the_silkscreen_stays_until_the_rule_is_turned_on():
    """An experimental rule."""
    for name in (KIMPORT, KLC):
        assert [r.id for r in RULES if not BUILT_IN[name][r.id]] == ["silkscreen"]
        plan = _plan(footprints=[_drawn(SOIC, LONG, "(fp_line (start -9 -9) (end 9 9) LINE)")])
        assert "silkscreen" not in _fixes(plan, BUILT_IN[name])
        (line,) = geo.shapes(plan.footprints[0].node, "F.SilkS")
        assert geo.points_of(line) == [(-9, -9), (9, 9)]
    old = {k: v for k, v in BUILT_IN[KIMPORT].items() if not k.startswith("silk")}
    assert clean(old)["silkscreen"] is False       # a configuration made before this rule


@pytest.mark.parametrize("turn", range(4))
def test_the_triangle_points_to_the_centre(turn):
    """Pin 1 at each corner."""
    def turned(x, y):
        return [(x, y), (-y, x), (-x, -y), (y, -x)][turn]

    pads = [PAD.format(n, *turned(x, y), *((1.95, 0.6) if turn % 2 == 0 else (0.6, 1.95)))
            for n, x, y in ((1, -2.475, -1.27), (2, -2.475, 0), (3, -2.475, 1.27),
                            (4, 2.475, 1.27), (5, 2.475, 0), (6, 2.475, -1.27))]
    plan = _plan(footprints=[_drawn(pads, LONG if turn % 2 == 0 else LONG[::-1])])
    _, _, (mark,) = _silk(plan)
    corner, a, b = geo.points_of(mark)
    assert corner[1] == a[1] and corner[0] == b[0]                # sides parallel to the pads
    assert math.hypot(*corner) < min(math.hypot(*a), math.hypot(*b))


def test_the_mark_keeps_the_width_of_its_line():
    """Also when only the line widths are changed."""
    plan = _plan(footprints=[_drawn(SOIC, LONG)])
    _silk(plan)
    again = _plan(footprints=[plan.footprints[0].node])
    fixes = _fixes(again, {"silkscreen": False, "silk_line": 0.2})
    assert "silkscreen 0.2 mm" in fixes["lines"].text
    (mark,) = [n for n in geo.shapes(again.footprints[0].node, "F.SilkS") if is_mark(n)]
    assert geo.numbers(find(find(mark, "stroke"), "width")) == [0.1]


def test_without_room_in_the_courtyard_the_line_shows_pin_1():
    """A case that covers its pads: a header, a BGA."""
    pads = [PAD.format(n, x, y, 0.8, 0.8) for n, x, y in (
        (1, -2, -2), (2, 2, -2), (3, 2, 2), (4, -2, 2))]
    plan = _plan(footprints=[_drawn(pads, (3, 3))])
    fix, lines, marks = _silk(plan)
    assert fix.sure and "an open line shows pad 1" in fix.text and not marks
    corners = {(x, y): min(outline.to_segment((x, y), s) for n in lines for s in outline.lines_of(n))
               for x in (-3.11, 3.11) for y in (-3.11, 3.11)}
    assert corners.pop((-3.11, -3.11)) > 0.6 and max(corners.values()) < 1e-6


def test_a_round_case_is_drawn_with_arcs():
    line = '(stroke (width 0.1) (type solid)) (fill no) (layer "F.Fab")'
    fab = f"(fp_circle (center 0 0) (end 4 0) {line})"
    pads = [PAD.format(n, x, 0, 1.2, 1.2) for n, x in ((1, -2), (2, 2), (3, 4))]
    plan = _plan(footprints=[_drawn(pads, None, fab=fab)])
    _, lines, _ = _silk(plan, {"silk_mark": NO_MARK})
    (arc,) = lines
    assert str(arc[0]) == "fp_arc" and _away(arc, geo.pads(plan.footprints[0].node)) > 0.2
    assert geo.shapes_box([arc]).x1 == pytest.approx(-4.11)


BAR = "(fp_line (start {0} -1.4) (end {0} 1.4) LINE)"


@pytest.mark.parametrize("prefix, names, silk, pad, sure", [
    ("D", ("K", "A"), "", 1, True),
    ("D", ("A", "K"), "", 2, False),                # the cathode is not pad 1
    ("D", ("K", "A"), BAR.format(3), 1, False),     # the archive says something else
    ("D", ("1", "2"), BAR.format(-3), 1, True),
    ("D", ("1", "2"), "", 1, False),                # nothing says it
    ("C", ("+", "-"), "", 1, True),
    ("C", ("-", "+"), "", 2, False),
    ("C", ("1", "2"), "", None, True),              # a part without direction
    ("R", ("1", "2"), BAR.format(-3), None, True),
])
def test_a_part_with_two_pads_is_marked_on_the_right_one(prefix, names, silk, pad, sure):
    symbol = _symbol(replace=[('"Reference" "U"', f'"Reference" "{prefix}"')])
    for name, (_, pin) in zip(names, pins_of(symbol)):
        find(pin, "name")[1] = name
    plan = _plan([symbol], [_two(silk=silk)])
    fix, _, marks = _silk(plan)
    assert fix.sure is sure and fix.applied is sure
    if pad is None:
        assert not marks and "shows" not in fix.text
        return
    assert f"shows pad {pad}" in fix.text
    if not sure:
        assert "datasheet" in fix.note and len(marks) == 0      # as it came, until it is ticked
        plan.standard.choices[fix.key] = True
        _, _, marks = _silk(plan)
    assert (geo.shapes_box(marks).center[0] < 0) is (pad == 1)


def test_a_mark_that_does_not_fit_goes_out_of_the_courtyard():
    plan = _plan([], [_drawn([PAD.format(n, x, y, 1.4, 1.2) for n, x, y in (
        (1, -1, -0.8), (2, 1, -0.8), (3, 1, 0.8), (4, -1, 0.8))], (1.5, 1.2))])
    fix, _, (mark,) = _silk(plan)
    assert fix.applied and "outside" in fix.note
    assert _away(mark, geo.pads(plan.footprints[0].node)) < 0.5


def test_without_a_case_the_silkscreen_stays():
    for fab in ("", '(fp_circle (center 0 0) (end 0.2 0) (stroke (width 0.1) (type solid)) '
                    '(fill no) (layer "F.Fab"))'):
        plan = _plan(footprints=[_drawn(SOIC, None, "(fp_line (start -2 -3) (end 2 -3) LINE)", fab)])
        fix, lines, _ = _silk(plan)
        assert fix is None and geo.points_of(lines[0]) == [(-2, -3), (2, -3)]


def test_an_arc_is_as_large_as_it_looks():
    arc = parse('(fp_arc (start 0 -2) (mid 2 0) (end 0 2) (layer "F.Fab"))')
    assert geo.shapes_box([arc]).farthest_side(geo.Box(0, -2, 2, 2)) < 1e-6
    arc = parse('(fp_arc (start 1.8 0.9) (mid -2 0) (end 1.8 -0.9) (layer "F.Fab"))')
    assert geo.shapes_box([arc]).farthest_side(geo.Box(-2, -2, 1.8, 2)) < 0.02


# --------------------------------------------------------------- names
def test_the_user_chooses_the_names(tmp_path):
    plan = _plan([_symbol()], [_two()])
    symbol, footprint = plan.items
    footprint.model = tmp_path / "part.STEP"
    st.standardize(plan, {})
    assert st.rename(plan, st.SYMBOL, symbol, " My part ") == ""
    assert st.rename(plan, st.FOOTPRINT, footprint, "SOD/123") == ""
    assert st.rename(plan, st.MODEL, footprint, "body.step") == ""
    st.standardize(plan, {})
    assert symbol.name == ki.symbol_name(symbol.node) == ki.get_property(
        symbol.node, "Value") == "My_part"
    assert all(str(u[1]).startswith("My_part_") for u in find_all(symbol.node, "symbol"))
    assert footprint.name == ki.footprint_name(footprint.node) == symbol.footprint == "SOD_123"
    value = [t for t in find_all(footprint.node, "fp_text") if str(t[1]) == "value"]
    assert [str(t[2]) for t in value] == ["SOD_123"]
    assert footprint.model_name == "body.step"
    assert st.rename(plan, st.MODEL, footprint, "v1.2.STP") == ""
    st.standardize(plan, {})
    assert footprint.model_name == "v1.2.step"
    st.standardize(plan, {})                       # the links are found again each time
    assert symbol.footprint == "SOD_123"
    assert st.rename(plan, st.SYMBOL, symbol, "  ") == "a name is needed"


def test_two_items_of_an_import_cannot_have_the_same_name(tmp_path):
    plan = _plan([], [_two("A"), _two("B"), _two("C")])
    a, b, c = plan.footprints
    a.model = b.model = tmp_path / "1.step"
    c.model = tmp_path / "2.step"
    st.standardize(plan, {})
    assert "already a footprint" in st.rename(plan, st.FOOTPRINT, a, "b")
    assert "already a 3D model" in st.rename(plan, st.MODEL, a, "2")
    assert st.rename(plan, st.MODEL, a, "3") == ""                # shared by a and b
    st.standardize(plan, {})
    assert [f.model_name for f in plan.footprints] == ["3.step", "3.step", "2.step"]


def test_new_footprint_format_keeps_its_shape():
    plan = _plan(footprints=[parse(fx.fp("FP"))])
    fixes = _fixes(plan)
    node = plan.footprints[0].node
    assert not fixes["courtyard"].sure             # no body on the fabrication layer
    assert not find_all(node, "fp_text") or str(find_all(node, "fp_text")[0][1]) == "user"
    assert len(find_all(node, "property")) == 2
    plan.standard.choices[fixes["courtyard"].key] = True
    _fixes(plan)
    (rect,) = geo.shapes(plan.footprints[0].node, "F.CrtYd")
    assert find(find(rect, "stroke"), "width")[1] == "0.05"


def _pads_of(plan):
    return {str(p[1]): p for p in find_all(plan.footprints[0].node, "pad")}


def test_rectangular_pads_are_rounded():
    plan = _plan(footprints=[_old_footprint('''
      (pad 3 thru_hole rect (at 5 0) (size 1.7 1.7) (drill 1) (layers *.Cu *.Mask))
      (pad 4 smd rect (at 9 0) (size 4 5) (layers F.Cu F.Mask))
      (pad 5 smd oval (at 0 9) (size 1 2) (layers F.Cu F.Mask))
      (pad 6 smd roundrect (at 0 5) (size 1 1) (layers F.Cu F.Mask) (roundrect_rratio 0.3))''')])
    assert _fixes(plan)["round_pads"].text.startswith("4 rectangular pads")
    pads = _pads_of(plan)
    ratio = {n: geo.numbers(find(p, "roundrect_rratio")) for n, p in pads.items()}
    assert ratio == {"1": [0.125], "2": [0.125], "3": [0.125], "4": [0.0625], "5": [], "6": [0.3]}
    assert pads["5"][3] == "oval" and pads["4"][3] == "roundrect"
    assert _pads_of(plan)["4"][4:6] == [["at", "9", "0"], ["size", "4", "5"]]
    _fixes(plan, {"round_pads": False})
    assert _pads_of(plan)["1"][3] == "rect"


def test_solder_mask_expansion():
    pad = "(pad {} smd rect (at {} 9) (size 1 1) (layers F.Cu F.Mask) (solder_mask_margin {}))"
    plan = _plan(footprints=[_old_footprint(
        pad.format(3, 0, 0.102) + pad.format(4, 5, -0.1) + pad.format(5, 9, 1))])
    fix = _fixes(plan)["mask"]
    assert fix.applied and "(was 0.102)" in fix.text and "2 pad(s) keep" in fix.note
    node, pads = plan.footprints[0].node, _pads_of(plan)
    assert find(node, "solder_mask_margin") == ["solder_mask_margin", "0.05"]
    own = {n: geo.numbers(find(p, "solder_mask_margin")) for n, p in pads.items()}
    assert own == {"1": [], "2": [], "3": [], "4": [-0.1], "5": [1]}

    close = "(pad {} smd rect (at {} 9) (size 0.2 1) (layers F.Cu F.Mask) (solder_mask_margin {}))"
    plan = _plan(footprints=[_old_footprint(close.format(3, 0, 0) + close.format(4, 0.35, 0))])
    fix = _fixes(plan)["mask"]
    assert fix.applied and "0.05 mm of solder mask between" in fix.note
    every = "".join(close.format(n, n, 0.05) for n in range(3))
    fp = parse(f'(footprint "FP" (layer "F.Cu") {every})')
    assert "mask" not in _fixes(_plan(footprints=[fp]))       # already right, pad by pad


def _sop(*marks):
    """Eight pads and a body, from a real archive, with marks beside them."""
    pads = "".join(f'(pad "{i + 1}" smd roundrect (at {x} {y}) (size 1.56 0.4) '
                   '(layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.125))'
                   for i, (x, y) in enumerate((x, y) for x in (-2.88, 2.88)
                                              for y in (-0.975, -0.325, 0.325, 0.975)))
    body = "".join(f'(fp_line (start {a} {b}) (end {c} {d}) (stroke (width 0.1) (type solid)) '
                   '(layer "F.Fab"))' for a, b, c, d in (
                       (-2.25, -1.5, 2.25, -1.5), (-2.25, 1.5, 2.25, 1.5),
                       (-2.25, -1.5, -2.25, 1.5), (2.25, -1.5, 2.25, 1.5)))
    return parse('(footprint "FP" (version 20241229) (generator "x") (layer "F.Cu") (attr smd) '
                 + pads + body + "".join(marks) + ")")


def _mark(shape, layer="F.Fab"):
    return f'({shape} (stroke (width 0.2) (type solid)) (layer "{layer}"))'


@pytest.mark.parametrize("marks", [
    (), (_mark("fp_circle (center -4.44 -1.375) (end -4.34 -1.375)"),),
    (_mark("fp_line (start -5 0) (end -3.8 0)"), _mark("fp_line (start -4.4 -0.6) (end -4.4 0.6)")),
    (_mark("fp_poly (pts (xy -4.6 -1) (xy -4.2 -1) (xy -4.4 -0.7))"),)],
    ids=["none", "dot", "plus sign", "triangle"])
def test_a_mark_beside_the_part_does_not_widen_its_outline(marks):
    plan = _plan(footprints=[_sop(*marks)])
    _fixes(plan)
    node = plan.footprints[0].node
    assert geo.shapes_box(geo.shapes(node, "F.CrtYd")) == geo.Box(-3.91, -1.75, 3.91, 1.75)
    (copy_of_ref,) = [t for t in find_all(node, "fp_text") if str(t[1]) == "user"]
    assert geo.numbers(find(copy_of_ref, "at"))[:2] == [0, 0]
    assert len(geo.shapes(node, "F.Fab")) == 4 + len(marks)            # the mark stays


def test_what_belongs_to_the_part_counts_in_its_outline():
    lead = _mark("fp_rect (start -4 0.8) (end -3 1.1)")                 # on a pad
    pin = _mark("fp_line (start 2.25 0) (end 4.2 0)")                   # tied to the body
    assert geo.body_box(_sop(lead, pin)) == geo.Box(-4, -1.5, 4.2, 1.5)
    second = _mark("fp_rect (start 5 -1) (end 8 1)")                    # as large as the body
    assert geo.body_box(_sop(second)) == geo.Box(-2.25, -1.5, 8, 1.5)


def test_connectors_have_a_wider_courtyard():
    symbol = _symbol(replace=[('"Reference" "U"', '"Reference" "J"')])
    plan = _plan([symbol], [_old_footprint()])
    assert "margin 0.5" in _fixes(plan)["courtyard"].text


# --------------------------------------------------------------- the whole
def test_nothing_left_to_fix_the_second_time():
    plan = _plan([_symbol("PART_1", _prop("MPN", "PART-1"))], [_old_footprint()])
    _fixes(plan)
    again = _plan([copy.deepcopy(plan.symbols[0].node)], [copy.deepcopy(plan.footprints[0].node)])
    assert _fixes(again) == {}


def test_everything_can_be_undone():
    symbol, fp = _symbol("PART_1", _prop("MPN", "PART-1")), _old_footprint()
    before = dumps(symbol), dumps(fp)
    plan = _plan([symbol], [fp])
    _fixes(plan)
    assert plan.symbols[0].name == "PART-1"
    assert _fixes(plan, {r.id: False for r in RULES}) == {}
    assert (dumps(plan.symbols[0].node), dumps(plan.footprints[0].node)) == before
    assert plan.symbols[0].name == "PART_1"


def test_a_rule_that_touches_a_pin_or_a_pad_is_dropped(monkeypatch):
    def rename_a_pin(sym, ctx):
        find(pins_of(sym)[0][1], "name")[1] = "OTHER"
        return "renamed"

    def shrink_a_pad(fp, ctx):
        find(find(fp, "pad"), "size")[1] = "0.1"
        return "shrunk"

    def move_a_pad(fp, ctx):
        find(find(fp, "pad"), "at")[1] = "9"
        return "moved"

    monkeypatch.setitem(st.SYMBOL_RULES, "body", rename_a_pin)
    monkeypatch.setitem(st.FOOTPRINT_RULES, "lines", shrink_a_pad)
    monkeypatch.setitem(st.FOOTPRINT_RULES, "courtyard", move_a_pad)
    plan = _plan([_symbol()], [_old_footprint()])
    fixes = _fixes(plan)
    assert "dropped" in fixes["body"].note and "dropped" in fixes["lines"].note
    assert "dropped" in fixes["courtyard"].note
    assert "OTHER" not in dumps(plan.symbols[0].node)
    assert find(find(plan.footprints[0].node, "pad"), "size")[1] == "0.6"
    assert find(find(plan.footprints[0].node, "pad"), "at")[1] != "9"


# --------------------------------------------------------------- 3D model
PADS = geo.pads(parse('(footprint "F" (pad "1" smd rect (at -2 -1) (size 1 0.6)) '
                      '(pad "2" smd rect (at -2 1) (size 1 0.6)) '
                      '(pad "3" smd rect (at 2 0) (size 1 0.6)))'))


def _block(x1, y1, z1, x2, y2, z2):
    return [(x, y, z) for x in (x1, x2) for y in (y1, y2) for z in (z1, z2)]


# A body on three feet, y up as in the 3D view: matches PADS.
PART = [_block(-1.6, -1.5, 0.1, 1.6, 1.5, 1.0), _block(-2.2, 0.8, 0, -1.6, 1.2, 0.3),
        _block(-2.2, -1.2, 0, -1.6, -0.8, 0.3), _block(1.6, -0.2, 0, 2.2, 0.2, 0.3)]
BODY = geo.Box(-1.6, -1.5, 1.6, 1.5)


def test_a_well_placed_model_is_left_alone():
    assert check(PART, PADS, BODY, Placement()).placement is None


@pytest.mark.parametrize("wrong", [
    Placement((0.7, -3, 1.5)), Placement(rotate=(90, 0, 0)), Placement(rotate=(0, 0, 90)),
    Placement((1, 2, 3), (-90, 0, 180))])
def test_a_misplaced_model_is_brought_back(wrong):
    verdict = check(PART, PADS, BODY, wrong)
    assert verdict.sure and verdict.best == 1.0
    placed = [apply(verdict.placement.matrix, p) for s in PART for p in s]
    wanted = [p for s in PART for p in s]
    assert all(max(abs(a - b) for a, b in zip(p, q)) < 0.01 for p, q in zip(placed, wanted))


def test_the_case_is_aligned_with_the_outline_not_the_leads():
    long_foot = _block(1.6, -0.2, 0, 2.4, 0.2, 0.3)       # the whole part is off centre
    verdict = check(PART[:3] + [long_foot], PADS, BODY, Placement((0, 0, 1)))
    assert verdict.placement.offset == (0, 0, 0)


def test_a_square_part_needs_its_mark_to_find_pin_1():
    names = ((-2, 0), (0, 2), (2, 0), (0, -2))     # pin 1 on the left
    pads = [geo.Pad(str(i + 1), "smd", "rect", geo.Box(x - .5, y - .5, x + .5, y + .5))
            for i, (x, y) in enumerate(names)]
    feet = [_block(x - .2, y - .2, 0, x + .2, y + .2, 0.2) for x, y in names]
    case = [_block(-1.6, -1.6, 0.1, 1.6, 1.6, 1.0)]
    lying = Placement(rotate=(90, 0, 0))
    assert check(case + feet, pads, None, lying).sure       # every angle gives the same view
    corner = [_block(-1.6, 1.2, 1.0, -1.2, 1.6, 1.3)]
    verdict = check(case + feet + corner + [_block(1, -1, 1.0, 1.4, 1, 1.3)], pads, None, lying)
    assert verdict.placement and not verdict.sure and "pin 1" in verdict.note


def test_leads_a_little_higher_than_the_tab():
    """MC7812ACD2TR4G: only the tab seemed to touch the board, and the model was laid down."""
    leads = [_block(-2.2, y - .2, 0.05, -1.6, y + .2, 0.3) for y in (-1, 1)]
    verdict = check([PART[0], PART[3]] + leads, PADS, BODY, Placement())
    assert verdict.placement is None and verdict.current == 1.0


# A diode on its two leads. Its case is over the pads too, so it touches them on its side.
DIODE = [_block(-1.3, -.7, .1, 1.3, .7, .7), _block(-1.8, -.3, 0, -1.3, .3, .4),
         _block(1.3, -.3, 0, 1.8, .3, .4)]
DIODE_PADS = [geo.Pad(str(i + 1), "smd", "rect", geo.Box(x - .6, -.4, x + .6, .4))
              for i, x in enumerate((-1.6, 1.6))]


@pytest.mark.parametrize("body", [None, geo.Box(-1.3, -.7, 1.3, .7)])
def test_the_case_is_not_a_lead(body):
    assert check(DIODE, DIODE_PADS, body, Placement()).placement is None
    verdict = check(DIODE, DIODE_PADS, body, Placement(rotate=(90, 0, 0)))
    placed = _moved(DIODE, verdict.placement)
    assert verdict.sure and min(p[2] for p in placed[1]) == pytest.approx(0)
    assert min(p[2] for p in placed[0]) == pytest.approx(0.1)


def test_the_outline_refuses_a_model_on_its_side():
    chip = [_block(-1.6, -.8, 0, 1.6, .8, 0.5)]
    pads = [geo.Pad(str(i + 1), "smd", "rect", geo.Box(x - .5, -.9, x + .5, .9))
            for i, x in enumerate((-1.5, 1.5))]
    verdict = check(chip, pads, geo.Box(-1.6, -.8, 1.6, .8), Placement(rotate=(90, 0, 0)))
    assert verdict.sure and max(p[2] for p in _moved(chip, verdict.placement)[0]) == 0.5


def test_the_origin_of_the_model_tells_the_angle():
    """Both ways fit the pads, but only one without moving the model."""
    solids = [[(x, y + 1, z) for x, y, z in s] for s in DIODE + [_block(-1, 0, .7, -.8, .5, .8)]]
    pads = [geo.Pad(p.number, p.kind, p.shape, geo.Box(p.box.x1, -1.4, p.box.x2, -.6))
            for p in DIODE_PADS]
    verdict = check(solids, pads, None, Placement(rotate=(90, 0, 0)))
    assert verdict.sure and verdict.placement == Placement()


def test_the_drawing_of_the_footprint_tells_the_angle():
    """XT60: two round pins, and two corners cut on one side only."""
    outline = [(-3, -2), (2, -2), (3, -1), (3, 1), (2, 2), (-3, 2)]
    solids = [[(x, y, z) for x, y in outline for z in (0, 4)],
              _block(-1.7, -.2, -3, -1.3, .2, 0), _block(1.3, -.2, -3, 1.7, .2, 0)]
    pads = _pads(" ".join(f'(pad "{i}" thru_hole circle (at {x} 0) (size 1.6 1.6) (drill 1))'
                          for i, x in ((1, -1.5), (2, 1.5))))
    lying, body = Placement(rotate=(90, 0, 0)), geo.Box(-3, -2, 3, 2)
    assert not check(solids, pads, body, lying).sure
    assert check(solids, pads, body, lying, outline).placement == Placement()
    turned = check(solids, pads, body, lying, [(-x, y) for x, y in outline])
    assert turned.sure and turned.placement.rotate == (0, 0, 180)


def test_the_drawing_is_the_one_of_the_archive(monkeypatch):
    """The silkscreen rule draws it again from the case, without the corners that are cut."""
    outline = [(-3, -2), (2, -2), (3, -1), (3, 1), (2, 2), (-3, 2)]
    lines = " ".join(f'(fp_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (layer "F.SilkS"))'
                     for a, b in zip(outline, outline[1:] + outline[:1]))
    pins = " ".join(f'(pad "{i}" thru_hole circle (at {x} 0) (size 1.6 1.6) (drill 1) '
                    '(layers "*.Cu"))' for i, x in ((1, -1.5), (2, 1.5)))
    plan = _plan(footprints=[parse('(footprint "XT60" (fp_rect (start -3 -2) (end 3 2) '
                                   f'(layer "F.Fab")) {lines} {pins})')])
    plan.footprints[0].model = Path("XT60.step")
    solids = [[(-x, y, z) for x, y in outline for z in (0, 4)],         # the other way round
              _block(-1.7, -.2, -3, -1.3, .2, 0), _block(1.3, -.2, -3, 1.7, .2, 0)]
    solids = _moved(solids, Placement(rotate=(90, 0, 0)))               # and on its side
    monkeypatch.setattr("kimport.standard.model.read_solids", lambda path: solids)
    fixes = _fixes(plan, {"silkscreen": True, "model": True})
    assert "silkscreen" in fixes and fixes["model"].sure
    (verdict,) = plan.standard.verdicts.values()
    case = _moved(solids, verdict.placement)[0]
    assert {(round(x), round(y)) for x, y, _ in case} == set(outline)


def test_a_doubtful_position_is_ticked_until_the_user_unticks_it(monkeypatch):
    solids = [_block(-3, -1.5, 0, 2.5, 1.5, 4), PINS[0], PINS[1]]
    solids = _moved(solids, Placement((7, 0, 0), (90, 0, 0)))
    monkeypatch.setattr("kimport.standard.model.read_solids", lambda path: solids)
    plan = _plan(footprints=[parse(
        '(footprint "F" (pad "1" thru_hole rect (at -2 -1) (size 1.6 1.6) (drill 1)) '
        '(pad "2" thru_hole circle (at -2 1) (size 1.6 1.6) (drill 1)))')])
    plan.footprints[0].model = Path("F.step")
    fix = _fixes(plan)["model"]
    assert fix.applied and fix.doubtful and not fix.sure and "pin 1" in fix.note
    assert ki.footprint_models(plan.footprints[0].node)
    plan.standard.choices[fix.key] = False
    assert not _fixes(plan)["model"].applied
    assert not ki.footprint_models(plan.footprints[0].node)


def test_the_pegs_give_the_position():
    """A PCIe connector: its pegs are lower than its contacts, and not in the middle."""
    pegs = [_block(x - .3, .7, -2, x + .3, 1.3, 0.5) for x in (-1, .5)]
    bare = _pads(" ".join(f'(pad "" np_thru_hole circle (at {x} -1) (size 1 1) (drill 1))'
                          for x in (-1, .5)))
    verdict = check(PART + pegs, PADS + bare, None, Placement((5, 3, 1)))
    assert verdict.sure and verdict.placement.offset == pytest.approx((0, 0, 0), abs=0.01)


def test_a_model_that_does_not_match_is_not_moved():
    verdict = check([_block(0, 0, 0, 0.2, 0.2, 1)], PADS, BODY, Placement())
    assert verdict.placement is None and "do not match" in verdict.note


# A body on the board, with its pins 3 mm below: matches HOLES.
HOLES = ('(pad "1" thru_hole rect (at -2 -1) (size 1.6 1.6) (drill 1)) '
         '(pad "2" thru_hole circle (at -2 1) (size 1.6 1.6) (drill 1)) '
         '(pad "3" thru_hole oval (at 2 0 90) (size 2 1.6) (drill oval 1.4 1))')
PINS = [_block(x - .2, y - .2, -3, x + .2, y + .2, 0.5) for x, y in ((-2, 1), (-2, -1), (2, 0))]
PIN_PART = [_block(-2.6, -1.5, 0, 2.6, 1.5, 4)] + PINS
PIN_BODY = geo.Box(-2.6, -1.5, 2.6, 1.5)


def _pads(text):
    return geo.pads(parse(f'(footprint "F" {text})'))


def _moved(solids, by):
    return [[apply(by.matrix, p) for p in s] for s in solids]


def test_the_hole_of_a_pad_is_read():
    holes = [p.hole for p in _pads(HOLES)]
    assert holes[0] == geo.Box(-2.5, -1.5, -1.5, -0.5)
    assert (round(holes[2].width, 3), round(holes[2].height, 3)) == (1, 1.4)
    assert PADS[0].hole is None


@pytest.mark.parametrize("wrong", [
    Placement((0.7, -3, 1.5)), Placement(rotate=(90, 0, 0)), Placement(rotate=(0, 0, 90)),
    Placement((1, 2, 3), (-90, 0, 180))])
def test_the_pins_of_a_misplaced_model_go_in_the_holes(wrong):
    verdict = check(PIN_PART, _pads(HOLES), PIN_BODY, wrong)
    assert verdict.sure and verdict.best == 1.0
    placed = [p for s in _moved(PIN_PART, verdict.placement) for p in s]
    wanted = [p for s in PIN_PART for p in s]
    assert all(max(abs(a - b) for a, b in zip(p, q)) < 0.01 for p, q in zip(placed, wanted))


@pytest.mark.parametrize("height", [0, 1.5])         # on the board, or held above it
def test_a_through_hole_model_in_its_holes_is_left_alone(height):
    verdict = check(PIN_PART, _pads(HOLES), PIN_BODY, Placement((0, 0, height)))
    assert verdict.placement is None and not verdict.note


def test_a_height_is_not_corrected_without_asking():
    verdict = check(PIN_PART, _pads(HOLES), PIN_BODY, Placement((0, 0, -1)))
    assert verdict.placement.offset == (0, 0, 0)
    assert not verdict.sure and "height" in verdict.note


def test_the_shoulders_of_the_pins_rest_on_the_board():
    """Like a TO-220: the top of its pins is too wide for the holes."""
    shoulders = [_block(x - .7, y - .2, -1, x + .7, y + .2, 0.5) for x, y in ((-2, 1), (2, 0))]
    verdict = check(PIN_PART + shoulders, _pads(HOLES), PIN_BODY, Placement(rotate=(90, 0, 0)))
    assert verdict.sure and verdict.placement.offset == (0, 0, 1)


def test_two_pins_do_not_tell_the_direction():
    solids = [_block(-3, -1.5, 0, 2.5, 1.5, 4), PINS[0], PINS[1]]
    pads = _pads('(pad "1" thru_hole rect (at -2 -1) (size 1.6 1.6) (drill 1)) '
                 '(pad "2" thru_hole circle (at -2 1) (size 1.6 1.6) (drill 1))')
    verdict = check(solids, pads, None, Placement((4, 0, 0), (90, 0, 0)))
    assert verdict.best == 1.0 and not verdict.sure and "pin 1" in verdict.note


def test_a_part_with_pins_and_flat_contacts():
    """Like many USB connectors: the tabs go through the board, the contacts lie on it."""
    tabs = [_block(x - .2, 2.8, -1, x + .2, 3.2, 0.5) for x in (-2, 2)]
    pads = PADS + _pads(" ".join(f'(pad "S" thru_hole oval (at {x} -3) (size 1.2 2) '
                                 '(drill oval 0.8 1.5))' for x in (-2, 2)))
    verdict = check(PART + tabs, pads, None, Placement((1, 1, 0), (90, 0, 0)))
    assert verdict.sure and verdict.best == 1.0
    assert min(p[2] for s in _moved(PART, verdict.placement) for p in s) == pytest.approx(0)


def test_a_via_is_not_a_hole_for_a_pin():
    vias = _pads('(pad "4" thru_hole circle (at 0 0) (size 0.5 0.5) (drill 0.2))')
    assert check(PART, PADS + vias, BODY, Placement()).placement is None
    assert check(PART, PADS + vias, BODY, Placement(rotate=(90, 0, 0))).sure


def test_thin_pins_and_wide_tabs_find_their_holes():
    """Like a USB-C connector with a row of thin pins: their holes are hardly bigger than vias,
    and the middle of the copper is not the middle of the pins."""
    thin, tabs = [(x, 2) for x in (-1.5, -.7, .1, .9)], [(-3, -2), (3, -2)]
    pads = _pads(" ".join(
        f'(pad "{x}" thru_hole circle (at {x} {-y}) (size {size} {size}) (drill {drill}))'
        for part, size, drill in ((thin, 0.65, 0.4), (tabs, 2, 1.3)) for x, y in part))
    pins = [_block(x - .1, y - .1, -2, x + .1, y + .1, 1) for x, y in thin + tabs]
    verdict = check([_block(-3, -5, 0, 3, 2.5, 3)] + pins, pads, None, Placement((0, 4, 0)))
    assert verdict.sure and verdict.best == 1.0
    assert verdict.placement.offset == pytest.approx((0, 0, 0), abs=0.01)


def test_a_peg_goes_in_a_hole_without_copper():
    peg = [_block(-.4, -.4, -1, .4, .4, 0.5)]
    bare = _pads('(pad "" np_thru_hole circle (at 0 0) (size 1 1) (drill 1))')
    assert check(PART + peg, PADS + bare, BODY, Placement()).placement is None


def test_a_model_without_its_pins_is_not_moved():
    verdict = check(PIN_PART[:1], _pads(HOLES), PIN_BODY, Placement((0, 0, 1)))
    assert verdict.placement is None and "do not match" in verdict.note


def _step(unit="SI_UNIT(.MILLI.,.METRE.)", part_first=True):
    """One segment, in a part turned a quarter around z and moved by 10 in an assembly."""
    reps, axes = ("#11,#12", "#20,#21") if part_first else ("#12,#11", "#21,#20")
    return f"""ISO-10303-21;
DATA;
#1=CARTESIAN_POINT('',(1.,0.,0.)); #2=CARTESIAN_POINT('a;b',(2.,0.,5.E-1));
#3=VERTEX_POINT('',#1); #4=VERTEX_POINT('',#2); #5=EDGE_CURVE('',#3,#4,#6,.T.); #6=LINE('',#1,#7);
#8=MANIFOLD_SOLID_BREP('',#5);
#9=(LENGTH_UNIT() NAMED_UNIT(*) {unit});
#10=(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNIT_ASSIGNED_CONTEXT((#9)) );
#11=ADVANCED_BREP_SHAPE_REPRESENTATION('',(#20,#8),#10);
#12=SHAPE_REPRESENTATION('',(#20,#21),#10);
#13=(REPRESENTATION_RELATIONSHIP('','',{reps})
REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#14) SHAPE_REPRESENTATION_RELATIONSHIP());
#14=ITEM_DEFINED_TRANSFORMATION('','',{axes});
#15=CARTESIAN_POINT('',(0.,0.,0.)); #16=DIRECTION('',(0.,0.,1.)); #17=DIRECTION('',(1.,0.,0.));
#18=CARTESIAN_POINT('',(10.,0.,0.)); #19=DIRECTION('',(0.,1.,0.));
#20=AXIS2_PLACEMENT_3D('',#15,#16,#17); #21=AXIS2_PLACEMENT_3D('',#18,#16,#19);
#30=PRODUCT_DEFINITION('part','',$,$); #31=PRODUCT_DEFINITION('assembly','',$,$);
#32=PRODUCT_DEFINITION_SHAPE('','',#30); #33=PRODUCT_DEFINITION_SHAPE('','',#31);
#34=SHAPE_DEFINITION_REPRESENTATION(#32,#11); #35=SHAPE_DEFINITION_REPRESENTATION(#33,#12);
#36=NEXT_ASSEMBLY_USAGE_OCCURRENCE('','','',#31,#30,$); #37=PRODUCT_DEFINITION_SHAPE('','',#36);
#38=CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#13,#37);
ENDSEC;
"""


@pytest.mark.parametrize("part_first", [True, False])    # SolidWorks: the assembly first
def test_step_assembly(tmp_path, part_first):
    path = tmp_path / "a.step"
    path.write_text(_step(part_first=part_first))
    (solid,) = read_solids(path)
    assert [tuple(round(v, 6) for v in p) for p in solid] == [(10, 1, 0), (10, 2, 0.5)]
    again = "#40=ADVANCED_BREP_SHAPE_REPRESENTATION('',(#8),#10);\nENDSEC;\n"
    path.write_text(_step(part_first=part_first).replace("ENDSEC;\n", again))
    assert read_solids(path) == [solid]             # listed twice, but there is only one
    path.write_text(_step("SI_UNIT($,.METRE.)"))
    assert round(read_solids(path)[0][0][0]) == 10000
    mm = ("(CONVERSION_BASED_UNIT('MILLIMETRE',#50)LENGTH_UNIT()NAMED_UNIT(*));\\n"
          "#50=LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE({}),#51);\\n"
          "#51=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT({},.METRE.))")
    for number, prefix, size in (("1.0", ".MILLI.", 10), ("25.4", ".MILLI.", 254),
                                 ("2.54E-5", "$", 0.254)):          # Molex; inches; mils
        path.write_text(_step().replace("(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.))",
                                        mm.format(number, prefix)))
        assert round(read_solids(path)[0][0][0], 6) == size
    path.write_text("not a STEP file")
    with pytest.raises(StepError):
        read_solids(path)


# --------------------------------------------------------------- merging pins
def _pins_symbol(pins, marks=""):
    """``pins``: type, number, name, y; all on the left side."""
    text = "".join(
        f'(pin {kind} line (at -7.62 {y} 0) (length 2.54) '
        f'(name "{name}" (effects (font (size 1.27 1.27)))) '
        f'(number "{number}" (effects (font (size 1.27 1.27)))))' for kind, number, name, y in pins)
    return parse(f'(symbol "P" (property "Reference" "U" (at 0 0 0)) (property "Value" "P" '
                 f'(at 0 0 0)) (symbol "P_1_1" (rectangle (start -5.08 20) (end 5.08 -20) '
                 f'(stroke (width 0.254) (type default)) (fill (type none))) '
                 f'{marks}{text}))')


def _pin_table(node):
    """number -> name, type, y of the connection"""
    return {pin_text(p, "number"): (pin_text(p, "name"), str(p[1]),
                                        geo.numbers(find(p, "at"))[1]) for _, p in pins_of(node)}


def test_similar_pins_become_one():
    arrow = "(polyline (pts (xy -6 {0}) (xy -7 {0})))"
    pins = [("passive", "A10", "VSS_1", 0), ("power_in", "A2", "VSS_2", 10),
            ("passive", "[7,B1-B3]", "VSS", 5), ("input", "1", "EN", 15), ("passive", "2", "NC", -5),
            ("passive", "3", "NC", -10)]
    plan = _plan([_pins_symbol(pins, arrow.format(0) + arrow.format(10))])
    before = _pin_table(plan.symbols[0].node)
    assert MERGE not in _fixes(plan, {MERGE: False})
    fix = _fixes(plan, {"arrows": False, "stack_hide": False})[MERGE]
    assert fix.applied and fix.part == "VSS"
    assert fix.text == "VSS_1, VSS_2, VSS → VSS[6] [7, A2, A10, B1, B2, B3]"
    table = _pin_table(plan.symbols[0].node)
    assert table.pop("[7,A2,A10,B1,B2,B3]") == ("VSS[6]", "power_in", 5)        # with room around
    assert "0" not in _number_sizes(plan).values()
    assert table == {n: before[n] for n in "123"}             # not connected is not a signal
    assert not find_all(find_all(plan.symbols[0].node, "symbol")[0], "polyline")

    plan.standard.choices[fix.key] = False
    _fixes(plan)
    assert _pin_table(plan.symbols[0].node) == before


def _number_sizes(plan):
    return {pin_text(p, "number"): find(find(find(find(p, "number"), "effects"), "font"), "size")[1]
            for _, p in pins_of(plan.symbols[0].node)}


def test_the_numbers_of_a_stacked_pin_are_hidden():
    pins = [("power_in", "1", "VIN", 0), ("power_in", "2", "VIN", 5), ("input", "3", "EN", 7.5),
            ("power_in", "[4-6]", "GND", -5)]                # it came stacked
    plan = _plan([_pins_symbol(pins)])
    _fixes(plan)
    assert _number_sizes(plan) == {"[1,2]": "0", "3": "1.27", "[4-6]": "0"}
    assert _pin_table(plan.symbols[0].node)["[1,2]"][2] == 5         # the highest: no text there
    _fixes(plan, {"text": False})
    assert _number_sizes(plan)["[1,2]"] == "0"
    _fixes(plan, BUILT_IN[KLC])
    assert set(_number_sizes(plan).values()) == {"1.27"}


def test_a_stacked_pin_can_be_stacked_again():
    pins = [("power_in", "[1,2]", "GND[2]", 0), ("power_in", "3", "GND", 5),
            ("input", "4", "D[1]", 10), ("input", "5", "D[2]", 15)]     # a bus, not a count
    plan = _plan([_pins_symbol(pins)])
    fixes = [f for f in st.standardize(plan, {}).fixes if f.rule == MERGE]
    assert [f.text for f in fixes] == ["GND[2], GND → GND[3] [1, 2, 3]"]
    plan = _plan([_pins_symbol(pins)])
    _fixes(plan, BUILT_IN[KLC])                          # the convention: the name alone
    assert _pin_table(plan.symbols[0].node)["[1,2,3]"][0] == "GND"


def test_pins_that_may_be_two_signals_wait_for_the_user():
    plan = _plan([_pins_symbol([("passive", "1", "OUT_1", 0), ("passive", "2", "OUT_2", 5),
                                ("passive", "3", "VIN", 10), ("passive", "4", "VIN", 15),
                                ("passive", "5", "VCCIO_1", -5), ("passive", "6", "VCCIO_2", -10)])])
    fixes = {f.part: f for f in st.standardize(plan, {}).fixes if f.rule == MERGE}
    assert {k: f.applied for k, f in fixes.items()} == {"OUT": False, "VIN": True, "VCCIO": False}
    assert "datasheet" in fixes["OUT"].note
    plan.standard.choices[fixes["OUT"].key] = True
    st.standardize(plan, {})
    assert _pin_table(plan.symbols[0].node)["[1,2]"][0] == "OUT[2]"


def test_pin_length():
    def ends(plan):
        return [pin_ends(p)[:2] for _, p in pins_of(plan.symbols[0].node)]

    plan = _plan([_pins_symbol([("input", "1", "A", 0), ("input", "102", "B", 2.54),
                                ("input", "3", "C", 5.08)])])
    fix = _fixes(plan)["pins"]
    assert fix.applied and fix.text == "5.08 mm, 200 mils (was 2.54)"
    assert ends(plan)[0] == ((-10.16, 0), (-5.08, 0))         # the body does not move
    _fixes(plan, BUILT_IN[KLC])                               # three characters: 3.81 mm
    assert ends(plan)[0] == ((-8.89, 0), (-5.08, 0))
    _fixes(plan, {"pin_length": 3})
    assert ends(plan)[0] == ((-7.62, 0), (-5.08, 0))          # off the grid: not applied


# --------------------------------------------------------------- configurations
def test_the_values_come_from_the_configuration():
    plan = _plan(footprints=[_old_footprint()])
    _fixes(plan, {"silk_line": 0.15, "pad_ratio": 25, "mask_margin": 0.07, "fp_text_size": 0.8,
                  "courtyard_margin": 0.4})
    node = plan.footprints[0].node
    assert find(geo.shapes(node, "F.SilkS")[0], "width")[1] == "0.15"
    assert _pads_of(plan)["1"][-1] == ["roundrect_rratio", "0.25"]
    assert find(node, "solder_mask_margin")[1] == "0.07"
    assert geo.shapes_box(geo.shapes(node, "F.CrtYd")).x1 == -2.4
    assert "(size 0.8 0.8)" in dumps(node)


def test_the_convention_leaves_the_mask_to_the_board():
    pad = "(pad 3 smd rect (at 0 9) (size 1 1) (layers F.Cu F.Mask) (solder_mask_margin 0.1))"
    plan = _plan(footprints=[_old_footprint(pad)])
    assert _fixes(plan, BUILT_IN[KLC])["mask"].text == "value of the board (was 0.1)"
    assert "solder_mask_margin" not in dumps(plan.footprints[0].node)
    assert "mask" not in _fixes(_plan(footprints=[_old_footprint()]), BUILT_IN[KLC])


def test_values_edited_by_hand_are_made_usable():
    values = clean({"silk_line": "x", "fab_line": 99, "pad_ratio": float("nan"), "lines": 0,
                    "body_line": True, "unknown": 1})
    assert values == {**BUILT_IN[KIMPORT], "fab_line": 1, "lines": False}
    assert clean(None) == BUILT_IN[KIMPORT]
    assert all(clean(v) == v for v in BUILT_IN.values())


def test_computing_changes_nothing_until_it_is_committed():
    plan = _plan([_symbol("PART_1", _prop("MPN", "PART-1"))])
    node = plan.symbols[0].node
    outcome = st.compute(plan, {})
    assert plan.symbols[0].node is node and not plan.standard.fixes and not plan.standard.revision
    st.commit(plan, outcome)
    assert plan.symbols[0].name == "PART-1" and plan.standard.revision == 1


def test_contacts_larger_than_the_pads():
    """A Raspberry Pi Pico: the corners of its contacts all fall beside the pads."""
    pads, solids = [], []

    def block(x1, x2, y1, y2, z1, z2):
        """Standing on its edge, as some sites give their models."""
        return [(x, z, -y) for x in (x1, x2) for y in (y1, y2) for z in (z1, z2)]

    for i, (x, y) in enumerate((x, y) for x in (-9.7, 9.7) for y in range(-8, 9, 2)):
        pads.append(geo.Pad(str(i + 1), "smd", "rect", geo.Box(x - 0.5, y - 0.5, x + 0.5, y + 0.5)))
        solids.append(block(x - 0.8, x + 0.8, y - 0.8, y + 0.8, 0, 1))
    solids.append(block(-10.5, 10.5, -10, 10, 0.1, 1))
    verdict = check(solids, pads, geo.Box(-10.5, -10, 10.5, 10), Placement())
    assert verdict.current < 0.5 and verdict.best == 1
    assert verdict.placement.offset == (0, 0, 0) and abs(verdict.placement.rotate[0]) == 90
    wide = [block(-10.5, 10.5, -10, 10, 0, 1)]                # the whole underside is no contact
    assert check(wide, pads, None, Placement()).placement is None
