"""Conversions and drawings made by the real kicad-cli (skipped if KiCad is not installed)."""

import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "plugin"), str(ROOT / "tests")]

import fixtures as fx  # noqa: E402
from kimport.importer import import_archive  # noqa: E402
from kimport.kicad_env import find_kicad_cli  # noqa: E402
from kimport.kicadcli import KicadCli  # noqa: E402
from kimport.library import Library  # noqa: E402
from kimport.preview import Previewer  # noqa: E402
from kimport.profile import LibraryProfile  # noqa: E402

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


def test_drawings_can_be_displayed(tmp_path):
    wx = pytest.importorskip("wx")
    from drawings import SvgView, svg_size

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
