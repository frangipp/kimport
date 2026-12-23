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
from kimport.kicad.sexpr import dumps, parse_file
from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile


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
    assert (root / "MyLib3D" / "TPS62130RGTR.stp").is_file()

    symlib = parse_file(root / "MyLib.kicad_sym")
    (s,) = ki.top_symbols(symlib)
    assert ki.get_property(s, "Footprint") == "MyLib:QFN50P300X300X100-17N"
    # Vendor properties are kept.
    assert ki.get_property(s, "Mouser Part Number") == "595-TPS62130RGTR"

    fpn = parse_file(root / "MyLib.pretty" / "QFN50P300X300X100-17N.kicad_mod")
    (model,) = ki.footprint_models(fpn)
    # Path relative to the project folder, without a variable.
    assert str(model[1]) == "../libs/MyLib3D/TPS62130RGTR.stp"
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
    assert str(ki.footprint_models(fpn)[0][1]).endswith("MyLib3D/TO-220-3_UL.step")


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
    assert res.backup_dir and (res.backup_dir / "MyLib.kicad_sym").is_file()


def test_ambiguous_footprint_is_reported(lib, dl):
    plan = Importer(lib).analyze(fx.two_variants(dl))
    assert plan.symbols[0].footprint is None
    assert any("choose manually" in w for w in plan.warnings)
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
    assert Path(path).is_absolute() and path.replace("\\", "/").endswith("/b/Lib3D/SOT-23-3.step")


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
