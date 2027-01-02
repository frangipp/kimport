"""From an archive to a library: provider, links, conflicts, conversions."""

import os
import sys
import zipfile
from pathlib import Path

import pytest

import fixtures as fx
from kimport.importing.archive import ArchiveError
from kimport.importing.importer import Importer, import_archive
from kimport.importing.watcher import DownloadWatcher
from kimport.kicad import items as ki
from kimport.kicad.kicadcli import KicadCli
from kimport.kicad.sexpr import dumps, find, parse_file
from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile
from kimport.standard.engine import standardize


@pytest.mark.parametrize("maker,source,dist", [
    (fx.samacsys, "samacsys", "mouser"),
    (fx.ultralibrarian, "ultralibrarian", None),
    (fx.snapeda, "snapeda", None),
    (fx.generic, "generic", None),
])
def test_detect_source(lib, dl, maker, source, dist):
    plan = Importer(lib).analyze(maker(dl))
    try:
        assert plan.source.source == source
        assert plan.source.distributor == dist
    finally:
        plan.cleanup()


def test_reference_from_archive_name(lib, dl):
    plan = Importer(lib).analyze(fx.samacsys(dl))
    assert plan.reference == "TPS62130RGTR"
    plan.cleanup()


def test_import_samacsys_creates_layout_and_links(lib, dl):
    res = import_archive(fx.samacsys(dl), lib)
    root = lib.root
    assert (root / "MyLib.kicad_sym").is_file()
    assert (root / "MyLib.pretty" / "QFN50P300X300X100-17N.kicad_mod").is_file()
    assert (root / "MyLib.3dshapes" / "TPS62130RGTR.step").is_file()

    symlib = parse_file(root / "MyLib.kicad_sym")
    (s,) = ki.top_symbols(symlib)
    assert ki.get_property(s, "Footprint") == "MyLib:QFN50P300X300X100-17N"
    # Vendor properties are kept.
    assert ki.get_property(s, "Mouser Part Number") == "595-TPS62130RGTR"

    fpn = parse_file(root / "MyLib.pretty" / "QFN50P300X300X100-17N.kicad_mod")
    (model,) = ki.footprint_models(fpn)
    # Path relative to the project folder, without a variable.
    assert str(model[1]) == "../libs/MyLib.3dshapes/TPS62130RGTR.step"
    # The original model's rotation is preserved.
    assert "(rotate (xyz -90 0 0))" in dumps(fpn)
    assert any("symbol MyLib:TPS62130RGTR" in w for w in res.written)
    assert lib.history()[-1]["source"] == "samacsys"


def test_import_prefers_modern_over_legacy(lib, dl):
    plan = Importer(lib).analyze(fx.samacsys(dl))
    assert [s.name for s in plan.symbols] == ["TPS62130RGTR"]  # the .lib is ignored
    plan.cleanup()


def test_import_ultralibrarian_relinks_footprint_lib(lib, dl):
    import_archive(fx.ultralibrarian(dl), lib)
    (s,) = ki.top_symbols(lib.load_symbols())
    assert ki.get_property(s, "Footprint") == "MyLib:TO-220-3_UL"
    fpn = parse_file(lib.fp_dir / "TO-220-3_UL.kicad_mod")
    # No model in the original footprint: one is added (same name as the footprint).
    assert str(ki.footprint_models(fpn)[0][1]).endswith("MyLib.3dshapes/TO-220-3_UL.step")


def test_several_imports_accumulate_in_one_library(lib, dl):
    for maker in (fx.samacsys, fx.ultralibrarian, fx.snapeda, fx.generic):
        import_archive(maker(dl), lib)
    assert sorted(lib.symbol_names()) == ["ATMEGA328P-AU", "LM317", "MYPART", "TPS62130RGTR"]
    assert len(lib.footprint_names()) == 4
    assert parse_file(lib.sym_file)  # the file stays valid


def test_reimport_identical_is_skipped(lib, dl):
    a = fx.samacsys(dl)
    import_archive(a, lib)
    res = import_archive(a, lib)
    assert not res.written
    assert len(res.skipped) == 2
    assert len(lib.symbol_names()) == 1


def test_conflict_policies(lib, dl, tmp_path):
    import_archive(fx.generic(dl), lib)
    other = tmp_path / "other"
    other.mkdir()
    # Same name, different content.
    z = other / "MYPART.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("MYPART.kicad_sym", fx.sym("MYPART", "X:SOT-23-3").replace("IN", "VIN"))
        zf.writestr("SOT-23-3.kicad_mod", fx.fp("SOT-23-3", descr="other"))

    res = import_archive(z, lib, policy="skip")
    assert not res.written and lib.symbol_names() == ["MYPART"]

    res = import_archive(z, lib, policy="rename")
    assert sorted(lib.symbol_names()) == ["MYPART", "MYPART_1"]
    renamed = [s for s in ki.top_symbols(lib.load_symbols()) if ki.symbol_name(s) == "MYPART_1"][0]
    assert ki.get_property(renamed, "Footprint") == "MyLib:SOT-23-3_1"
    # Internal units are renamed with the symbol.
    assert {str(u[1]) for u in ki.find_all(renamed, "symbol")} == {"MYPART_1_0_1", "MYPART_1_1_1"}

    res = import_archive(z, lib, policy="replace")
    assert sorted(lib.symbol_names()) == ["MYPART", "MYPART_1"]
    assert [v.text for v in lib.versions.all()][-1] == "Import of MYPART"


def test_ambiguous_footprint_is_reported(lib, dl):
    plan = Importer(lib).analyze(fx.two_variants(dl))
    assert plan.symbols[0].footprint is None
    assert "X: footprint to choose" in plan.summary() and "(A, B)" in plan.summary()
    plan.cleanup()


def test_legacy_only_without_cli_is_reported(lib, dl):
    # .lib only + no kicad-cli: nothing to import, explicit error.
    with pytest.raises(ArchiveError, match="kicad-cli"):
        Importer(lib).analyze(fx.legacy_only(dl))


def test_zip_slip_is_rejected(lib, dl):
    with pytest.raises(ArchiveError):
        Importer(lib).analyze(fx.zip_slip(dl))


def test_absolute_model_path_without_project(tmp_path, dl, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "cfg"))
    lib = Library(LibraryProfile("Lib", str(tmp_path / "b")))
    import_archive(fx.generic(dl), lib)
    fpn = parse_file(lib.fp_dir / "SOT-23-3.kicad_mod")
    path = str(ki.footprint_models(fpn)[0][1])
    assert Path(path).is_absolute() and path.replace("\\", "/").endswith("/b/Lib.3dshapes/SOT-23-3.step")


def test_watcher_ignores_existing_and_waits_for_stable_size(dl):
    (dl / "old.zip").write_bytes(b"x")
    w = DownloadWatcher([dl], settle_s=0)
    assert w.poll() == []
    (dl / "new.zip").write_bytes(b"abc")
    assert w.poll() == []            # first sighting
    assert w.poll() == [dl / "new.zip"]
    assert w.poll() == []


FAKE_CLI = r'''import shutil, sys
from pathlib import Path
a = sys.argv[1:]
out = Path(a[a.index("--output") + 1]); src = Path(a[-1])
if a[0] == "sym":
    text = src.read_text(encoding="utf-8")
    if text.startswith("EESchema-LIBRARY"):  # "conversion" of a legacy .lib
        text = (Path(__file__).parent / "legacy.kicad_sym").read_text(encoding="utf-8")
    out.write_text(text.replace("(version 20241209)", "(version 20251024)"), encoding="utf-8")
else:
    out.mkdir(parents=True, exist_ok=True)
    for f in src.glob("*.kicad_mod"):
        shutil.copy(f, out / f.name)
'''


@pytest.fixture
def fake_cli(tmp_path):
    # Python script started by an executable suited to the OS: shebang script
    # elsewhere, .cmd wrapper on Windows (where a file without an extension is not
    # executable).
    script = tmp_path / "fake_kicad_cli.py"
    script.write_text(f"#!{sys.executable}\n{FAKE_CLI}", encoding="utf-8")
    (tmp_path / "legacy.kicad_sym").write_text(fx.sym("LEGACYPART"), encoding="utf-8")
    if os.name == "nt":
        exe = tmp_path / "kicad-cli.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = script
        exe.chmod(0o755)
    return KicadCli(exe)


def test_cli_upgrade_is_used_and_version_bumped(lib, dl, fake_cli):
    plan = Importer(lib, fake_cli).analyze(fx.generic(dl))
    assert plan.converted and plan.symbol_lib_version == "20251024"
    Importer(lib, fake_cli).apply(plan)
    plan.cleanup()
    assert ki.lib_version(lib.load_symbols()) == "20251024"


def test_legacy_symbol_converted_with_cli(lib, dl, fake_cli):
    plan = Importer(lib, fake_cli).analyze(fx.legacy_only(dl))
    assert [s.name for s in plan.symbols] == ["LEGACYPART"]
    plan.cleanup()


# ------------------------------------------------------- seen in real archives
def _archive(dl, files, name="part.zip"):
    return fx._zip(dl / name, files)


def _models(plan):
    return {f.name: f.model.name if f.model else None for f in plan.footprints}


def test_ultra_librarian_without_its_prefix(lib, dl):
    archive = _archive(dl, {"KiCADv6/2024-02-17_08-02-16.kicad_sym": fx.sym("B2B", "X").replace(
        "(in_bom yes)", '(in_bom yes) (property "OCTOPART" "" (at 0 0 0))'),
        "KiCADv6/footprints.pretty/X.kicad_mod": fx.fp("X")})
    assert Importer(lib).analyze(archive).source.source == "ultralibrarian"


def test_one_model_for_the_densities_of_a_footprint(lib, dl):
    footprints = {f"KiCADv6/footprints.pretty/{n}.kicad_mod": fx.fp(n) for n in ("D8", "D8-L", "D8-M")}
    symbol = {"KiCADv6/a.kicad_sym": fx.sym("LM358", "D8")}
    plan = Importer(lib).analyze(_archive(dl, {**symbol, **footprints, "D0008A.stp": fx.step("a")}))
    assert _models(plan) == dict.fromkeys(("D8", "D8-L", "D8-M"), "D0008A.stp")
    assert not plan.warnings and plan.symbols[0].footprint == "D8"
    plan = Importer(lib).analyze(_archive(dl, {
        **symbol, **footprints, "D8.step": fx.step("a"), "other.step": fx.step("b")}))
    assert set(_models(plan).values()) == {"D8.step"} and "other.step" in plan.warnings[0]


def test_the_same_model_in_two_formats(lib, dl):
    plan = Importer(lib).analyze(_archive(dl, {
        "a.kicad_sym": fx.sym("A", "SW_A"), "SW_A.kicad_mod": fx.fp("SW_A"),
        "109213.step": fx.step("a"), "109213.stp": fx.step("a")}))
    assert _models(plan) == {"SW_A": "109213.step"} and not plan.warnings


@pytest.mark.parametrize("extension", [".stp", ".STP", ".STEP", ".Step", ".step"])
def test_step_files_always_get_the_same_extension(lib, dl, extension):
    archive = _archive(dl, {"a.kicad_sym": fx.sym("A", "F"), "F.kicad_mod": fx.fp("F", "F1.5" + extension),
                            "F1.5" + extension: fx.step("a")})
    result = import_archive(archive, lib)
    assert [p.name for p in lib.model_dir.iterdir()] == ["F1.5.step"]
    (model,) = ki.footprint_models(parse_file(lib.fp_dir / "F.kicad_mod"))
    assert str(model[1]).endswith("/F1.5.step") and "3D model F1.5.step" in result.written
    plan = Importer(lib).analyze(archive)
    assert [x.conflict for x in plan.items] == ["identical"] * 2


def test_a_vrml_file_keeps_its_extension(lib, dl):
    import_archive(_archive(dl, {"a.kicad_sym": fx.sym("A", "F"), "F.kicad_mod": fx.fp("F"),
                                 "F.wrl": "#VRML V2.0 utf8"}), lib)
    assert [p.name for p in lib.model_dir.iterdir()] == ["F.wrl"]


def test_names_that_hold_one_another_are_linked(lib, dl):
    plan = Importer(lib).analyze(_archive(dl, {
        "a.kicad_sym": fx.sym("RP2350A-QFN60"), "RP2350A_QFN-60_EP.kicad_mod": fx.fp("a"),
        "RP2350B_QFN-80_EP.kicad_mod": fx.fp("b"), "RP2350A-QFN60.step": fx.step("a"),
        "RP2350B-QFN80.step": fx.step("b")}))
    assert _models(plan) == {"RP2350A_QFN-60_EP": "RP2350A-QFN60.step",
                             "RP2350B_QFN-80_EP": "RP2350B-QFN80.step"}
    assert plan.symbols[0].footprint == "RP2350A_QFN-60_EP"


def test_two_models_with_nearly_the_same_name_are_not_guessed(lib, dl):
    plan = Importer(lib).analyze(_archive(dl, {
        "APHF1608LSEE.kicad_mod": fx.fp("a"), "APHF1608.step": fx.step("a"),
        "APHF1608_.step": fx.step("b")}))
    assert _models(plan) == {"APHF1608LSEE": None} and len(plan.warnings) == 2


def test_an_empty_model_is_left_out(lib, dl):
    plan = Importer(lib).analyze(_archive(dl, {"A.kicad_mod": fx.fp("A"), "A.step": ""}))
    assert _models(plan) == {"A": None} and "is empty" in plan.warnings[0]


def test_plus_sign_in_a_file_name(lib, dl):
    plan = Importer(lib).analyze(_archive(dl, {
        "a.kicad_sym": fx.sym("A", "T1644+4C_MXM"), "T1644&plus_4C_MXM.kicad_mod": fx.fp("a"),
        "T1644&plus_4C_MXM-L.kicad_mod": fx.fp("b"), "R&D_1.kicad_mod": fx.fp("c")}))
    assert plan.symbols[0].footprint == "T1644+4C_MXM" and "R&D_1" in _models(plan)


# ------------------------------------------------------------- VRML models
def _wrl(size, extra=""):
    return ("#VRML V2.0 utf8\nShape { geometry IndexedFaceSet { coord DEF c Coordinate { point [\n"
            f"0 0 0, {size} 0 0, {size} {size} 1e-4 ] }} }} }}\n{extra}")


def _scale(footprint):
    return [float(v) for v in find(find(ki.footprint_models(footprint)[0], "scale"), "xyz")[1:]]


@pytest.mark.parametrize("text,scale", [
    (_wrl(1.2), 1), (_wrl(0.005), 393.701),            # tenths of an inch; metres
    (_wrl(0.005, "Transform { scale 100 100 100 }"), 1), ("#VRML V1.0 ascii", 1),
    (_wrl("oops"), 1)])
def test_a_vrml_model_is_used_when_there_is_no_step(lib, dl, text, scale):
    importer = Importer(lib)
    plan = importer.analyze(_archive(dl, {
        "A.kicad_sym": fx.sym("A", "A"), "A.kicad_mod": fx.fp("A"), "A.wrl": text}))
    assert _models(plan) == {"A": "A.wrl"} and "leaves it out of STEP exports" in plan.warnings[0]
    state = standardize(plan, {})
    assert "VRML" in "".join(state.notes)
    importer.apply(plan)
    written = parse_file(lib.fp_dir / "A.kicad_mod")
    assert _scale(written) == [scale] * 3 and (lib.model_dir / "A.wrl").read_text() == text
    assert ki.model_basename(ki.footprint_models(written)[0]) == "A.wrl"


def test_a_step_model_is_preferred_to_a_vrml_one(lib, dl):
    plan = Importer(lib).analyze(_archive(dl, {
        "A.kicad_mod": fx.fp("A"), "B.kicad_mod": fx.fp("B"),
        "A.step": fx.step("a"), "A.wrl": _wrl(0.005)}))
    assert _models(plan) == {"A": "A.step", "B": None} and not plan.warnings


def test_the_scale_chosen_by_the_author_is_kept(lib, dl):
    footprint = fx.fp("A").rstrip()[:-1] + (
        '(model "x/A.wrl" (offset (xyz 0 0 0)) (scale (xyz 0.3937 0.3937 0.3937)) '
        "(rotate (xyz 0 0 0))))")
    plan = Importer(lib).analyze(_archive(dl, {"A.kicad_mod": footprint, "A.wrl": _wrl(0.05)}))
    assert _scale(plan.footprints[0].node) == [0.3937] * 3
