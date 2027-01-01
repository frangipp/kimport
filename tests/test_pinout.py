"""The pins of a symbol against the pads of its footprint, before the import."""

import zipfile

import pytest

import fixtures as fx
from kimport.importing import pinout, review
from kimport.importing.importer import Importer
from kimport.importing.reader import read_archive
from kimport.kicad.kicadcli import KicadCli
from kimport.standard import engine
from kimport.standard.rules import BUILT_IN, KIMPORT

PAD_3 = '(pad "3" smd rect (at 0 -1.1) (size 0.6 0.7) (layers "F.Cu" "F.Paste" "F.Mask"))'


def _pad(number, kind="smd", layers='"F.Cu" "F.Mask"'):
    return f'(pad "{number}" {kind} rect (at 0 0) (size 0.6 0.6) (layers {layers}))'


def _archive(folder, symbol, footprint, name="X"):
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("X.kicad_sym", symbol)
        z.writestr("F.kicad_mod", footprint)
    return path


def _check(tmp_path, symbol=None, pads=PAD_3):
    """Pins and pads found alone, with other pads than the one numbered 3."""
    plan = read_archive(_archive(tmp_path / "zip", symbol or fx.sym("X", "L:F"),
                                 fx.fp("F").replace(PAD_3, pads)), KicadCli(None))
    try:
        found = pinout.check(plan)
        assert all(text in plan.summary() for m in found for text in m.texts(len(plan.symbols) > 1))
        return [(m.pins, m.pads) for m in found]
    finally:
        plan.cleanup()


def test_a_pin_without_a_pad_and_a_pad_without_a_pin_are_told(tmp_path):
    assert _check(tmp_path) == []
    assert _check(tmp_path, pads="") == [(["3 (OUT)"], [])]
    hole = _pad(3, "np_thru_hole", "")                      # no copper: seen in a real archive
    assert _check(tmp_path, pads=hole) == [(["3 (OUT)"], [])]
    assert _check(tmp_path, pads=PAD_3 + _pad(4)) == [([], ["4"])]
    assert _check(tmp_path, pads=_pad(10) + _pad(4)) == [(["3 (OUT)"], ["4", "10"])]


def test_a_pin_without_a_number_is_told(tmp_path):
    symbol = fx.sym("X", "L:F").replace('(number "3"', '(number ""')
    assert _check(tmp_path, symbol) == [(["without number (OUT)"], ["3"])]


@pytest.mark.parametrize("pads", [
    _pad(3),                                                # several pads with one number
    _pad(""),                                               # paste or mechanical pad
    _pad(4, "np_thru_hole", '"*.Cu" "*.Mask"'),             # hole without copper
    _pad(4, "thru_hole", '"*.Cu"'),                         # via under a thermal pad
    _pad("MP") + _pad("SH1") + _pad("P2"),                  # mounting tabs, shield
])
def test_what_is_normal_is_not_told(tmp_path, pads):
    assert _check(tmp_path, pads=PAD_3 + pads) == []


@pytest.mark.parametrize("name", ["EP", "TAB", "A"])
def test_a_pad_with_letters_is_told_unless_it_only_holds_the_part(tmp_path, name):
    assert _check(tmp_path, pads=PAD_3 + _pad(name)) == [([], [name])]


def test_a_ball_named_like_a_mounting_tab_is_told(tmp_path):
    symbol = fx.sym("X", "L:F").replace('(number "3"', '(number "A1"')
    assert _check(tmp_path, symbol, _pad("A1") + _pad("P1")) == [([], ["P1"])]


def test_a_no_connect_pin_needs_no_pad(tmp_path):
    symbol = fx.sym("X", "L:F").replace("(pin output line", "(pin no_connect line")
    assert _check(tmp_path, symbol, "") == []


def test_a_stacked_pin_has_several_pads(tmp_path):
    symbol = fx.sym("X", "L:F").replace('(number "3"', '(number "[3-5]"')
    assert _check(tmp_path, symbol, PAD_3 + _pad(4) + _pad(5)) == []
    assert _check(tmp_path, symbol, PAD_3 + _pad(4)) == [(["5 (OUT)"], [])]


def test_a_derived_symbol_has_the_pins_of_its_parent(tmp_path):
    child = '(symbol "CHILD" (extends "X") (property "Footprint" "L:F" (at 0 0 0)))\n)'
    symbol = fx.sym("X", "L:F").rstrip()[:-1] + child
    assert _check(tmp_path, symbol) == []
    assert _check(tmp_path, symbol, "") == [(["3 (OUT)"], []), (["3 (OUT)"], [])]


def test_long_lists_are_cut():
    texts = pinout.Mismatch("X", "F", [], [str(n) for n in range(1, 13)]).texts()
    assert texts == ["Footprint: the symbol has no pin for pads 1, 2, 3, 4, 5, 6, 7, 8 and 4 more"]


def test_the_names_are_given_only_when_there_are_several(tmp_path):
    one = fx.sym("X", "L:F").rstrip()
    two = one[:-1] + one[one.index('(symbol "X"'):].replace('"X', '"Y')
    for symbols, texts in ((one, ["Symbol: the footprint has no pad for pin 3 (OUT)"]),
                           (two, [
                               f"Symbol {n}: the footprint F has no pad for pin 3 (OUT)"
                               for n in "XY"])):
        archive = _archive(tmp_path / str(len(texts)), symbols, fx.fp("F").replace(PAD_3, ""))
        plan = read_archive(archive, KicadCli(None))
        assert pinout.errors(plan) == texts
        plan.cleanup()


def test_the_standard_does_not_hide_nor_add_a_mismatch(tmp_path):
    """Stacking changes the numbers of the pins."""
    symbol = fx.sym("X", "L:F").replace('"IN"', '"GND"')
    plan = read_archive(_archive(tmp_path, symbol, fx.fp("F")), KicadCli(None))
    options = {**BUILT_IN[KIMPORT], "merge_pins": True}
    state = engine.standardize(plan, options)
    assert any(f.applied and f.rule == "merge_pins" for f in state.fixes)
    assert pinout.check(plan) == []
    plan.cleanup()


def test_review_checks_the_items_that_will_be_there(lib, tmp_path):
    """The existing footprint has no pad 3: it matters only if the user keeps it."""
    small = fx.fp("F").replace(PAD_3, "")
    changes = review.ChangeSet()

    def alerts(archive, **choices):
        plan = Importer(lib).analyze(archive)
        staged = review.StagedImport(lib.name, plan, archive.name)
        plan.symbols[0].resolution = choices.get("symbol")
        plan.footprints[0].resolution = choices.get("footprint")
        changes.stage(staged)
        group = review.build_review(lib, [], changes)[0]
        changes.unstage(staged)
        assert review.pin_errors([group]) == bool(group.pin_errors) and not group.unlinked
        return group.pin_errors

    first = _archive(tmp_path / "1", fx.sym("X", "L:F"), small)
    assert "pin 3 (OUT)" in alerts(first)[0]
    plan = Importer(lib).analyze(first)
    Importer(lib).apply(plan)                       # an alert does not block the import
    plan.cleanup()

    good = _archive(tmp_path / "2", fx.sym("X", "L:F").replace("IN", "VIN"), fx.fp("F"))
    assert alerts(good) == [] == alerts(good, symbol="replace", footprint="replace")
    assert "pin 3 (OUT)" in alerts(good, symbol="replace", footprint="skip")[0]
    assert alerts(good, symbol="skip", footprint="replace") == []
    assert alerts(good, symbol="skip", footprint="skip") == []      # nothing is written
