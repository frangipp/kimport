"""Conversions and drawings made by the real kicad-cli (skipped if KiCad is not installed)."""

import struct
import zipfile

import pytest

import fixtures as fx
from kimport.app.preview import Previewer
from kimport.importing.importer import Importer, import_archive
from kimport.kicad import items as ki
from kimport.kicad.env import find_kicad_cli
from kimport.kicad.kicadcli import KicadCli, KicadCliError
from kimport.kicad.scene import IDENTITY, board_around, read_glb
from kimport.kicad.sexpr import QStr, dumps, find, find_all, parse
from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile
from kimport.standard import engine as standardize

CLI = KicadCli(find_kicad_cli())
pytestmark = pytest.mark.skipif(not CLI.available, reason="kicad-cli not found")

LEGACY_MOD = """PCBNEW-LibModule-V1  2015-01-01
# encoding utf-8
Units mm
$INDEX
{name}
$EndINDEX
$MODULE {name}
Po 0 0 0 15 00000000 00000000 ~~
Li {name}
T0 0 -2 1 1 0 0.15 N V 21 N "U"
T1 0 2 1 1 0 0.15 N V 21 N "V"
$PAD
Sh "1" R 1 1 0 0 0
Dr 0 0 0
At SMD N 00888000
Ne 0 ""
Po 0 0
$EndPAD
$EndMODULE {name}
$EndLIBRARY
"""


def test_footprints_are_converted_even_if_the_output_folder_exists(tmp_path):
    files = [tmp_path / "NEW.kicad_mod", tmp_path / "a.mod", tmp_path / "b.mod"]
    files[0].write_text(fx.fp("NEW"))
    files[1].write_text(LEGACY_MOD.format(name="OLD_A"))
    files[2].write_text(LEGACY_MOD.format(name="OLD_B"))
    out = tmp_path / "out"
    out.mkdir()
    assert [f.stem for f in CLI.upgrade_footprints(files, out)] == ["NEW", "OLD_A", "OLD_B"]


def test_import_of_a_legacy_archive(tmp_path):
    archive = tmp_path / "LEGACYPART.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("LEGACYPART.lib", fx.LEGACY_LIB)
        z.writestr("LEGACYPART.mod", LEGACY_MOD.format(name="OLDFP"))
    lib = Library(LibraryProfile("Lib", str(tmp_path / "libs")))
    import_archive(archive, lib, cli=CLI)
    assert lib.symbol_names() == ["LEGACYPART"]
    assert [f.stem for f in lib.fp_dir.glob("*.kicad_mod")] == ["OLDFP"]


MERGED = """(kicad_sch (version 20250114) (generator "test") (paper "A4")
 (uuid "11111111-1111-1111-1111-111111111111") (lib_symbols {symbol})
 (label "NET" (at {x} {y} 180) (effects (font (size 1.27 1.27))) (uuid "11111111-1111-1111-1111-111111111112"))
 (symbol (lib_id "t:P") (at 100 100 0) (unit 1) (in_bom yes) (on_board yes) (dnp no)
  (uuid "11111111-1111-1111-1111-111111111113") (property "Reference" "U1" (at 100 90 0))
  (property "Value" "P" (at 100 92 0)) (instances (project "t"
   (path "/11111111-1111-1111-1111-111111111111" (reference "U1") (unit 1))))))"""


def test_merged_pins_stay_on_one_net(tmp_path):
    """The one thing that must never go wrong: every pad of a stacked pin is connected."""
    from test_standardize import _pins_symbol, _plan
    plan = _plan([_pins_symbol([("power_in", "1", "GND_1", 0), ("power_in", "2", "GND_2", 5.08),
                                ("power_in", "B3", "GND_3", 10.16), ("passive", "4", "EN", -5.08)])])
    standardize.standardize(plan, {})
    node = plan.symbols[0].node
    node[1] = QStr("t:P")
    sch, net = tmp_path / "t.kicad_sch", tmp_path / "t.net"
    sch.write_text(MERGED.format(symbol=dumps(node), y=100 - 10.16, x=100 - 10.16))
    CLI._run(["sch", "export", "netlist", "--output", str(net), str(sch)])
    nets = {str(find(n, "name")[1]): sorted(str(find(p, "pin")[1]) for p in find_all(n, "node"))
            for n in find_all(find(parse(net.read_text()), "nets"), "net")}
    assert nets.pop("/NET") == ["1", "2", "B3"] and list(nets.values()) == [["4"]]


def test_every_unit_of_a_symbol_is_drawn(tmp_path):
    from window.controls.drawings import svg_size
    unit = ('(symbol "T_{0}_1" (rectangle (start -5 5) (end 5 -5) (stroke (width 0.25) '
            '(type default)) (fill (type none))))')
    text = ('(kicad_symbol_lib (version 20241209) (generator "x") (symbol "T" {} '
            '(property "Reference" "U" (at 0 7 0)) (property "Value" "T" (at 0 9 0))))')
    sizes = []
    for count in (1, 12):
        lib = Library(LibraryProfile("Lib", str(tmp_path / str(count))))
        lib.sym_file.parent.mkdir(parents=True)
        lib.sym_file.write_text(text.format("".join(unit.format(i + 1) for i in range(count))))
        previewer = Previewer(CLI)
        data = previewer.library_item(lib, "symbol", "T")
        previewer.close()
        assert data.count(b"<g transform=\"translate") == (0 if count == 1 else count)
        sizes.append(svg_size(data))
    assert sizes[1][0] > 2 * sizes[0][0] and sizes[1][1] > sizes[0][1]


def test_drawings_can_be_displayed(tmp_path):
    wx = pytest.importorskip("wx")
    from window.controls.drawings import SvgView, svg_size

    lib = Library(LibraryProfile("Lib", str(tmp_path / "libs")))
    import_archive(fx.generic(tmp_path), lib, cli=CLI)
    previewer = Previewer(CLI)
    app = wx.GetApp() or wx.App(False)
    frame = wx.Frame(None)
    try:
        for kind, name in (("symbol", "MYPART"), ("footprint", "SOT-23-3")):
            data = previewer.library_item(lib, kind, name)
            assert min(svg_size(data)) > 0
            view = SvgView(frame, kind)
            view.set_svg(data)
            assert view.svg and not view.message
        view.set_svg(b"rubbish")
        assert view.svg is None and view.message == "cannot display the drawing"
    finally:
        previewer.close()
        frame.Destroy()
        app.ProcessPendingEvents()


def test_two_symbol_files_of_the_same_name(lib, dl):
    archive = fx._zip(dl / "part.zip", {
        "a/part.kicad_sym": fx.sym("ONE"), "b/part.kicad_sym": fx.sym("TWO"),
        "a/F.kicad_mod": fx.fp("F")})
    plan = Importer(lib, CLI).analyze(archive)
    assert [s.name for s in plan.symbols] == ["ONE", "TWO"] and not plan.warnings


def _real_step(tmp_path):
    """A STEP file that KiCad can read: another board."""
    board, step = tmp_path / "part.kicad_pcb", tmp_path / "F.step"
    board.write_text(dumps(board_around(parse(fx.fp("F")))))
    CLI._run(["pcb", "export", "step", "--board-only", "--output", str(step), str(board)])
    return step


@pytest.mark.parametrize("pads, scale", [("smd", 1), ("thru_hole", 2)])
def test_the_model_is_placed_like_kicad_does(lib, dl, tmp_path, pads, scale):
    """It is converted alone, then put on the board by kimport: the result must be the one of
    KiCad when it does everything, for a thin and a thick board."""
    step = _real_step(tmp_path)
    text = fx.fp("F", "F.step")
    if pads == "thru_hole":
        text = text.replace(" smd ", " thru_hole ").replace("(layers", "(drill 0.3) (layers")
    plan = Importer(lib, CLI).analyze(fx._zip(dl / "part.zip", {
        "P.kicad_sym": fx.sym("P", "F"), "F.kicad_mod": text, "F.step": step.read_text()}))
    (item,) = plan.footprints
    ki.place_model(item.node, "F.step", (1, -2, 3), (20, 30, -90))
    if scale != 1:
        ki.scale_model(item.node, "F.step", scale)
    board = board_around(item.node)
    assert (find(find(board, "general"), "thickness")[1] == "1.6") == (pads == "thru_hole")
    inside = find(board, "footprint")
    inside.extend(parse(dumps(m)) for m in ki.footprint_models(item.node))
    ki.set_model(inside, step.as_posix())
    (tmp_path / "whole.kicad_pcb").write_text(dumps(board))
    whole = read_glb(CLI.export_glb(tmp_path / "whole.kicad_pcb", tmp_path / "w.glb").read_bytes())
    previewer = Previewer(CLI)
    try:
        scene = previewer.scene(plan, item)
    finally:
        previewer.close()
    *meshes, _ = scene.meshes                             # the sides added by kimport
    assert [*scene.low, *scene.high] == pytest.approx([*whole.low, *whole.high], abs=1e-6)
    assert sorted((m.colour, len(m.corners)) for m in meshes) == sorted(
        (m.colour, len(m.corners)) for m in whole.meshes)
    assert sorted(m.height for m in meshes) == pytest.approx(
        sorted(m.height for m in whole.meshes), abs=1e-6)


def test_3d_view_of_a_pending_footprint(lib, dl, tmp_path):
    """KiCad reads the board, and its answer holds the model where the footprint puts it."""
    _real_step(tmp_path)
    files = {"P.kicad_sym": fx.sym("P", "F"), "F.kicad_mod": fx.fp("F", "F.step")}
    good = Importer(lib, CLI).analyze(fx._zip(dl / "good.zip", {
        **files, "F.step": (tmp_path / "F.step").read_text()}))
    bad = Importer(lib, CLI).analyze(fx._zip(dl / "bad.zip", {**files, "F.step": fx.step("F")}))
    previewer = Previewer(CLI)
    try:
        (item,) = good.footprints
        flat = previewer.scene(good, item)
        assert previewer.scene(good, item) is flat
        *_, edge = flat.meshes                            # joins the two sheets of solder mask
        heights = [y * 1000 for y in struct.unpack(f"<{len(edge.points) // 4}f", edge.points)[1::3]]
        sheets = [m.height * 1000 for m in flat.meshes            # green, not moved like a model
                  if m.colour[1] > 1.1 * m.colour[0] and m.matrix == IDENTITY]
        assert len(sheets) == 2 and all(m.colour[3] == 1 for m in flat.meshes)
        assert [min(heights), max(heights)] == pytest.approx(     # just past them
            [min(sheets) - 0.005, max(sheets) + 0.005], abs=0.001)
        ki.place_model(item.node, "F.step", (0, 0, 50), (0, 0, 0))
        previewer.forget(good)
        high = previewer.scene(good, item)
        assert high.high[1] - flat.high[1] > 0.04         # metres, y up
        with pytest.raises(KicadCliError):
            previewer.scene(bad, bad.footprints[0])
    finally:
        previewer.close()
