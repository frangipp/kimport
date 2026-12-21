import sys
import os
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as fx  # noqa: E402
from kimport import kicad_items as ki  # noqa: E402
from kimport.archive import ArchiveError  # noqa: E402
from kimport.importer import Importer, import_archive  # noqa: E402
from kimport.kicad_tables import LibTable  # noqa: E402
from kimport.library import Library  # noqa: E402
from kimport.profile import LibraryProfile  # noqa: E402
from kimport.sexpr import QStr, dumps, parse, parse_file  # noqa: E402
from kimport.watcher import DownloadWatcher  # noqa: E402


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    (tmp_path / "project").mkdir()
    return Library(LibraryProfile("MyLib", str(tmp_path / "libs")), tmp_path / "project")


@pytest.fixture
def dl(tmp_path):
    d = tmp_path / "downloads"
    d.mkdir()
    return d


# --------------------------------------------------------------- S-expressions
def test_sexpr_roundtrip_is_lossless():
    text = fx.sym("A", "L:F") + ""
    tree = parse(text)
    again = parse(dumps(tree))
    assert again == tree
    # Numbers stay identical strings (no conversion to float).
    assert "0.762" in dumps(tree)


def test_sexpr_quotes_and_escapes():
    tree = parse('(a "x \\"y\\"" b "" "multi\\nline")')
    assert tree == ["a", 'x "y"', "b", "", "multi\nline"]
    assert isinstance(tree[1], QStr) and not isinstance(tree[2], QStr)
    assert parse(dumps(tree)) == tree


# --------------------------------------------------------------- detection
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


# --------------------------------------------------------------- import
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
    import zipfile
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


# --------------------------------------------------------------- KiCad tables
def test_register_in_global_lib_tables(lib, tmp_path):
    cfg = tmp_path / "kicadcfg" / "10.0"
    cfg.mkdir(parents=True)
    (cfg / "sym-lib-table").write_text(
        '(sym_lib_table\n  (version 7)\n  (lib (name "Device")(type "KiCad")'
        '(uri "${KICAD10_SYMBOL_DIR}/Device.kicad_sym")(options "")(descr ""))\n)\n')
    (cfg / "fp-lib-table").write_text("(fp_lib_table\n  (version 7)\n)\n")
    assert lib.register("global") == {"sym-lib-table": "added", "fp-lib-table": "added"}
    assert lib.register("global") == {"sym-lib-table": "already present",
                                      "fp-lib-table": "already present"}
    t = LibTable(cfg / "sym-lib-table", "sym_lib_table")
    assert t.names() == ["Device", "MyLib"]
    text = (cfg / "sym-lib-table").read_text()
    assert f'(uri "{(lib.root / "MyLib.kicad_sym").as_posix()}")' in text
    assert (cfg / "sym-lib-table.kimport-bak").exists()


def test_register_requires_existing_tables(lib, tmp_path):
    with pytest.raises(FileNotFoundError):
        lib.register("global", tmp_path / "nowhere")


# --------------------------------------------------------------- watching
def test_watcher_ignores_existing_and_waits_for_stable_size(dl):
    (dl / "old.zip").write_bytes(b"x")
    w = DownloadWatcher([dl], settle_s=0)
    assert w.poll() == []
    (dl / "new.zip").write_bytes(b"abc")
    assert w.poll() == []            # first sighting
    assert w.poll() == [dl / "new.zip"]
    assert w.poll() == []


# --------------------------------------------------------------- kicad-cli (simulated)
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
    from kimport.kicadcli import KicadCli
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


# --------------------------------------------------------------- project tables
def test_register_in_project_tables_by_default(lib):
    res = lib.register()
    assert res == {"sym-lib-table": "added", "fp-lib-table": "added"}
    text = (lib.project_dir / "sym-lib-table").read_text()
    assert text.startswith("(sym_lib_table\n  (version 7)")
    assert '(uri "${KIPRJMOD}/../libs/MyLib.kicad_sym")' in text
    assert '${KIPRJMOD}/../libs/MyLib.pretty' in (lib.project_dir / "fp-lib-table").read_text()
    # New layout: the existing entry is updated, not duplicated.
    lib2 = Library(LibraryProfile("MyLib", str(lib.root), symbols="sym/{name}.kicad_sym"),
                   lib.project_dir)
    assert lib2.register()["sym-lib-table"] == "updated"
    assert LibTable(lib.project_dir / "sym-lib-table", "sym_lib_table").names() == ["MyLib"]
    lib2.unregister()
    assert LibTable(lib.project_dir / "sym-lib-table", "sym_lib_table").names() == []


def test_project_registration_needs_a_project(tmp_path):
    lib = Library(LibraryProfile("L", str(tmp_path / "b")))
    with pytest.raises(ValueError, match="project"):
        lib.register()


# --------------------------------------------------------------- layout
def test_custom_layout(tmp_path, dl):
    prof = LibraryProfile("Custom", str(tmp_path / "b"), symbols="symbols/{name}.kicad_sym",
                          footprints="footprints/{name}.pretty", models="3dmodels/{name}.3dshapes")
    assert prof.problems() == []
    lib = Library(prof, tmp_path)
    import_archive(fx.generic(dl), lib)
    assert (tmp_path / "b/symbols/Custom.kicad_sym").is_file()
    assert (tmp_path / "b/footprints/Custom.pretty/SOT-23-3.kicad_mod").is_file()
    fpn = parse_file(lib.fp_dir / "SOT-23-3.kicad_mod")
    assert str(ki.footprint_models(fpn)[0][1]) == "b/3dmodels/Custom.3dshapes/SOT-23-3.step"


@pytest.mark.parametrize("field,value,msg", [
    ("symbols", "{name}.lib", ".kicad_sym"),
    ("footprints", "../{name}.pretty", "relative"),
    ("models", "{name}.pretty", "distinct"),
    ("footprints", "C:/x/{name}.pretty", "relative"),
])
def test_layout_validation(field, value, msg):
    prof = LibraryProfile("L", "/tmp/x", **{field: value})
    assert any(msg in p for p in prof.problems())


def test_relocate_renames_library_and_updates_links(lib, dl):
    import_archive(fx.samacsys(dl), lib)
    new = Library(LibraryProfile("Parts", str(lib.root), symbols="sym/{name}.kicad_sym",
                                 footprints="fp/{name}.pretty", models="3d"), lib.project_dir)
    lib.relocate(new)
    assert not lib.sym_file.exists() and not lib.fp_dir.exists()
    (s,) = ki.top_symbols(new.load_symbols())
    assert ki.get_property(s, "Footprint") == "Parts:QFN50P300X300X100-17N"
    fpn = parse_file(new.fp_dir / "QFN50P300X300X100-17N.kicad_mod")
    assert str(ki.footprint_models(fpn)[0][1]) == "../libs/3d/TPS62130RGTR.stp"
    assert new.history()[-1]["library"] == "Parts"


def test_relink_converts_old_absolute_paths(lib, dl):
    import_archive(fx.generic(dl), lib)
    path = lib.fp_dir / "SOT-23-3.kicad_mod"
    absolute = (lib.model_dir / "SOT-23-3.step").as_posix()
    path.write_text(path.read_text().replace("../libs/MyLib3D/SOT-23-3.step", absolute))
    assert lib.relink_models() == 1
    assert '"../libs/MyLib3D/SOT-23-3.step"' in path.read_text()
    assert lib.relink_models() == 0


# --------------------------------------------------------------- add / remove
from kimport import catalog  # noqa: E402
from kimport.config import Config  # noqa: E402


def test_remove_component_keeps_shared_model(lib, dl):
    import_archive(fx.generic(dl), lib)
    res = import_archive(fx.samacsys(dl), lib)
    removed = lib.remove(res.component)
    assert "symbol MyLib:TPS62130RGTR" in removed
    assert lib.symbol_names() == ["MYPART"]
    assert lib.footprint_names() == ["SOT-23-3"]
    assert not (lib.model_dir / "TPS62130RGTR.stp").exists()
    assert (lib.last_backup_dir / "MyLib.pretty" / "QFN50P300X300X100-17N.kicad_mod").is_file()
    # A model still used by another footprint is not deleted.
    from kimport.library import Component
    lib.remove(Component(models=["SOT-23-3.step"]))
    assert (lib.model_dir / "SOT-23-3.step").exists()


def _two_libs(tmp_path):
    cfg = Config(project_dir=str(tmp_path / "project"))
    (tmp_path / "project").mkdir(exist_ok=True)
    cfg.set_profile(LibraryProfile("A", str(tmp_path / "libA")))
    cfg.set_profile(LibraryProfile("B", str(tmp_path / "libB"), models="models3d"))
    return cfg


def test_catalog_copy_and_remove_between_libraries(tmp_path, dl):
    cfg = _two_libs(tmp_path)
    libs = cfg.all_libraries()
    import_archive(fx.samacsys(dl), libs["A"])
    (entry,) = catalog.history_entries(libs)
    assert (entry.library, entry.reference, entry.status) == ("A", "TPS62130RGTR", "Imported")
    assert entry.source.distributor == "mouser"

    imp = Importer(libs["B"])
    res = imp.apply(catalog.copy_plan(entry, imp, libs))
    assert res.library == "B"
    (s,) = ki.top_symbols(libs["B"].load_symbols())
    assert ki.get_property(s, "Footprint") == "B:QFN50P300X300X100-17N"
    fpn = parse_file(libs["B"].fp_dir / "QFN50P300X300X100-17N.kicad_mod")
    assert str(ki.footprint_models(fpn)[0][1]) == "../libB/models3d/TPS62130RGTR.stp"

    entries = catalog.history_entries(libs)
    assert [(e.library, e.status) for e in entries] == [("A", "Imported"), ("B", "Imported")]
    libs["A"].remove(entries[0].component)
    assert libs["A"].symbol_names() == []
    assert [e.status for e in catalog.history_entries(libs)] == ["Removed", "Imported"]

    # Adding a removed component again: from its original archive.
    removed = catalog.history_entries(libs)[0]
    imp = Importer(libs["A"])
    assert catalog.copy_plan(removed, imp, libs) is None
    plan = catalog.plan_for(catalog.archive_rows([removed])[0], imp, libs)
    imp.apply(plan)
    plan.cleanup()
    assert libs["A"].symbol_names() == ["TPS62130RGTR"]
    assert catalog.find(catalog.history_entries(libs), "qfn50p300x300x100-17n", "A")


def test_config_migrates_v01_format(tmp_path):
    cfg = Config.from_dict({"library_root": "/x/lib", "library_name": "MyLib",
                            "path_var": "MYLIB_DIR", "policy": "rename"})
    assert cfg.active == "MyLib" and cfg.libraries[0].root == "/x/lib"
    assert cfg.policy == "rename" and cfg.configured
    path = tmp_path / "c.json"
    cfg.save(path)
    again = Config.load(path)
    assert again.libraries == cfg.libraries and "path_var" not in path.read_text()


def test_legacy_history_is_read(lib):
    lib.meta_dir.mkdir(parents=True)
    (lib.meta_dir / "history.jsonl").write_text(
        '{"date": "2026-12-01T10:00:00", "archive": "LIB_X.zip", "reference": "X", '
        '"source": "samacsys", "written": ["modèle 3D X.stp", "empreinte MyLib:FPX", '
        '"symbole MyLib:X -> MyLib:FPX"], "skipped": []}\n', encoding="utf-8")
    (e,) = catalog.history_entries({"MyLib": lib})
    assert e.component.symbols == ["X"] and e.component.footprints == ["FPX"]
    assert e.source.label.startswith("SamacSys") and e.status == "Removed"


def test_is_registered(lib):
    assert not lib.is_registered()
    lib.register()
    assert lib.is_registered()
    moved = Library(LibraryProfile("MyLib", str(lib.root), footprints="fp/{name}.pretty"),
                    lib.project_dir)
    assert not moved.is_registered()  # different address: needs updating


def test_library_pinned_as_favorite(lib, tmp_path):
    import json
    pro = lib.project_dir / "project.kicad_pro"
    pro.write_text(json.dumps({"board": {}, "libraries": {"pinned_symbol_libs": ["Device"],
                                                          "pinned_footprint_libs": []}}))
    assert lib.register()["favorite"] == "added"
    data = json.loads(pro.read_text())
    assert data["libraries"] == {"pinned_symbol_libs": ["Device", "MyLib"],
                                 "pinned_footprint_libs": ["MyLib"]}
    assert data["board"] == {} and lib.is_registered()
    assert lib.register()["favorite"] == "already present"
    # KiCad rewrote the .kicad_pro without the favourite: it must be put back.
    pro.write_text(json.dumps({"libraries": {}}))
    assert not lib.is_registered()
    lib.register()
    lib.unregister()
    assert json.loads(pro.read_text())["libraries"]["pinned_symbol_libs"] == []
    assert LibTable(lib.project_dir / "fp-lib-table", "fp_lib_table").names() == []


def test_global_favorite_in_kicad_common(lib, tmp_path):
    import json
    cfg = tmp_path / "kicadcfg" / "10.0"
    cfg.mkdir(parents=True)
    for t in ("sym_lib_table", "fp_lib_table"):
        (cfg / t.replace("_", "-")).write_text(f"({t}\n  (version 7)\n)\n")
    (cfg / "kicad_common.json").write_text(json.dumps({"session": {}}))
    assert lib.register("global")["favorite"] == "added"
    s = json.loads((cfg / "kicad_common.json").read_text())["session"]
    assert s["pinned_symbol_libs"] == ["MyLib"] and s["pinned_fp_libs"] == ["MyLib"]


def test_delete_library_files(tmp_path, dl):
    proj = tmp_path / "project"
    proj.mkdir()
    a = Library(LibraryProfile("A", str(tmp_path / "libs"), models="3d"), proj)
    b = Library(LibraryProfile("B", str(tmp_path / "libs"), models="3d"), proj)
    import_archive(fx.samacsys(dl), a)
    import_archive(fx.generic(dl), b)
    deleted = a.delete_files(keep=[b])
    assert not a.sym_file.exists() and not a.fp_dir.exists() and not a.history_file.exists()
    assert a.model_dir.exists() and (b.model_dir / "SOT-23-3.step").exists()  # shared folder
    assert str(a.model_dir) not in deleted
    assert b.symbol_names() == ["MYPART"]
    # Only library in the folder: everything goes, empty folders included (except backups).
    c = Library(LibraryProfile("C", str(tmp_path / "solo"), symbols="s/{name}.kicad_sym"), proj)
    import_archive(fx.generic(dl), c)
    c.delete_files()
    assert sorted(p.name for p in (tmp_path / "solo").iterdir()) == [".kimport"]
    trash = next((tmp_path / "solo" / ".kimport" / "trash").iterdir())
    assert (trash / "s" / "C.kicad_sym").is_file()  # recoverable


@pytest.mark.parametrize("layout", [
    {"models": "."}, {"models": "./"}, {"models": ""}, {"footprints": "./{name}.pretty"},
    {"models": ".kimport/3d"}, {"models": "3d", "footprints": "3d/{name}.pretty"},
])
def test_layout_rejects_root_reserved_and_nested(layout):
    assert LibraryProfile("L", "/tmp/x", **layout).problems()


def test_delete_never_touches_root_project_or_kimport(tmp_path, dl):
    proj = tmp_path / "libs"  # project and library in the same folder
    proj.mkdir()
    (proj / "project.kicad_pcb").write_text("do not delete")
    # Invalid profile (models = root) written by hand in the settings.
    lib = Library(LibraryProfile("A", str(proj), models="."), proj)
    import_archive(fx.generic(dl), lib)
    lib.begin()
    lib.write_footprint(parse(fx.fp("X")), "X")  # creates a backup
    lib.delete_files()
    assert (proj / "project.kicad_pcb").read_text() == "do not delete"
    assert (proj / ".kimport" / "backups").is_dir()
    assert not lib.sym_file.exists() and not lib.fp_dir.exists()


def test_delete_dialog_defaults_to_cancel():
    wx = pytest.importorskip("wx")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
    import config_panel as config_dialog
    assert config_dialog.DELETE_DIALOG_STYLE & wx.CANCEL_DEFAULT
    assert not config_dialog.DELETE_DIALOG_STYLE & wx.NO_DEFAULT


# --------------------------------------------------------------- parent KiCad
def test_find_kicad_ancestor_through_venv_launcher():
    from kimport.kicad_env import KICAD_EXES, find_ancestor, process_alive
    import os
    table = {50: (40, "python.exe"), 40: (30, r"C:\venv\Scripts\python.exe"),
             30: (1, "kicad.exe"), 1: (0, "System")}
    assert find_ancestor(50, table, KICAD_EXES) == 30
    assert find_ancestor(40, {40: (1, "explorer.exe"), 1: (0, "x")}, KICAD_EXES) is None
    assert process_alive(os.getpid())


def test_layout_tree_is_sorted_and_relative_to_project(tmp_path):
    from kimport.profile import layout_tree
    w = tmp_path / "w"
    assert layout_tree(LibraryProfile("Lib", str(w / "libs")), w / "proj") == [
        "${KIPRJMOD}/../libs/", "├── .kimport/", "├── Lib.pretty/", "├── Lib3D/",
        "└── Lib.kicad_sym"]
    x = tmp_path / "x"
    nested = LibraryProfile("Lib", str(x), symbols="sym/{name}.kicad_sym",
                            footprints="cad/{name}.pretty", models="cad/3d")
    assert layout_tree(nested) == [x.as_posix() + "/", "├── .kimport/", "├── cad/", "│   ├── 3d/",
                                   "│   └── Lib.pretty/", "└── sym/", "    └── Lib.kicad_sym"]


def test_display_and_expand_paths(tmp_path):
    from kimport.profile import display_path, expand_path
    w = tmp_path / "w"
    proj, libs = w / "proj", w / "libs"
    assert display_path(proj, proj) == "${KIPRJMOD}"
    assert display_path(libs / "a", proj) == "${KIPRJMOD}/../libs/a"
    assert display_path(libs, None) == libs.as_posix()
    assert Path(expand_path("${KIPRJMOD}/../libs", proj)) == libs
    other = str(tmp_path / "abs" / "x")
    assert expand_path(other, proj) == other


def test_sync_kicad_follows_profile(lib, tmp_path):
    cfg = tmp_path / "kicadcfg" / "10.0"
    cfg.mkdir(parents=True)
    for t in ("sym_lib_table", "fp_lib_table"):
        (cfg / t.replace("_", "-")).write_text(f"({t}\n  (version 7)\n)\n")
    names = lambda d: LibTable(d / "fp-lib-table", "fp_lib_table").names()  # noqa: E731
    lib.sync_kicad()
    assert names(lib.project_dir) == ["MyLib"] and names(cfg) == [] and lib.is_registered()
    lib.profile.scope = "global"
    lib.sync_kicad()
    assert names(lib.project_dir) == [] and names(cfg) == ["MyLib"] and lib.is_registered()
    lib.profile.kicad = False
    lib.sync_kicad()
    assert names(cfg) == []


def test_forget_hides_component_but_keeps_files(tmp_path, dl):
    cfg = _two_libs(tmp_path)
    libs = cfg.all_libraries()
    import_archive(fx.samacsys(dl), libs["A"])
    import_archive(fx.generic(dl), libs["A"])
    entries = catalog.history_entries(libs)
    catalog.forget(entries[0], libs)
    assert [e.reference for e in catalog.history_entries(libs)] == ["MYPART"]
    assert "TPS62130RGTR" in libs["A"].symbol_names()  # files kept
    import_archive(fx.samacsys(dl), libs["A"], policy="replace")  # imported again: tracked again
    assert len(catalog.history_entries(libs)) == 2


def test_legacy_french_lines_are_shown_in_english():
    assert catalog._english("empreinte MyLib:X (déjà présente, identique)") == \
        "footprint MyLib:X (already present, identical)"


def test_log_line_colours():
    pytest.importorskip("wx")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
    from ui_common import Dark, line_colour
    assert line_colour("  + footprint A:B") == Dark.OK
    assert line_colour("  ! 3D model x is not linked") == Dark.WARN
    assert line_colour("✗ x.zip: unreadable archive") == Dark.ERROR
    assert line_colour("  = symbol A (already present, identical)") == Dark.MUTED
    assert line_colour("Reference  : X") == Dark.FG


def test_worker_runs_jobs_in_order():
    wx = pytest.importorskip("wx")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
    from worker import Worker
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    w, out = Worker(), []
    for i in range(5):
        w.submit(lambda i=i: i * 2, lambda ok, r: out.append((ok, r)))
    w.submit(lambda: 1 / 0, lambda ok, r: out.append((ok, type(r).__name__)))
    import time
    t = time.time()
    while len(out) < 6 and time.time() - t < 5:
        wx.GetApp().ProcessPendingEvents()
        wx.Yield()
        time.sleep(0.01)
    assert out == [(True, 0), (True, 2), (True, 4), (True, 6), (True, 8),
                   (False, "ZeroDivisionError")]


def test_worker_shutdown_finishes_current_job_and_drops_queue():
    wx = pytest.importorskip("wx")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
    import threading
    import time
    from worker import Worker
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    started, ran = threading.Event(), []

    def slow():
        started.set()
        time.sleep(0.3)
        ran.append("slow")

    w = Worker()
    w.submit(slow, lambda ok, r: None)
    for i in range(3):
        w.submit(lambda i=i: ran.append(i), lambda ok, r: None)
    assert started.wait(5) and w.pending == 4
    assert w.shutdown(timeout=5)       # waits for the current task...
    assert ran == ["slow"]             # ...and drops the pending ones
    assert w.pending == 0 and not w.busy
    w.submit(lambda: ran.append("late"), lambda ok, r: None)  # ignored after the shutdown
    time.sleep(0.05)
    assert ran == ["slow"]


def test_dropdown_behaves_like_choice():
    wx = pytest.importorskip("wx")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
    from ui_common import DropDown
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    frame = wx.Frame(None)
    dd, got = DropDown(frame, ["A", "B", "C"]), []
    dd.Bind(wx.EVT_CHOICE, lambda e: got.append((e.GetSelection(), e.GetString())))
    assert dd.GetSelection() == wx.NOT_FOUND and dd.GetStringSelection() == ""
    assert dd.SetStringSelection("B") and dd.GetLabel() == "B" + DropDown.ARROW
    dd._pick(2)
    dd._pick(2)  # same choice: no event
    assert got == [(2, "C")]
    dd.SetString(2, "Z")
    assert dd.GetStringSelection() == "Z"
    dd.Delete(0)
    assert dd.GetStrings() == ["B", "Z"] and dd.GetStringSelection() == "Z"
    frame.Destroy()
