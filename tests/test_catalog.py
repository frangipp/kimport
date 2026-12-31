"""History of the imports, copies between libraries."""

import fixtures as fx
from kimport.app.config import Config
from kimport.importing import catalog
from kimport.importing.importer import Importer, import_archive
from kimport.kicad import items as ki
from kimport.kicad.sexpr import parse_file
from kimport.libraries.profile import LibraryProfile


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
    assert str(ki.footprint_models(fpn)[0][1]) == "../libB/models3d/TPS62130RGTR.step"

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


def test_legacy_history_is_read(lib):
    lib.meta_dir.mkdir(parents=True)
    (lib.meta_dir / "history.jsonl").write_text(
        '{"date": "2026-12-01T10:00:00", "archive": "LIB_X.zip", "reference": "X", '
        '"source": "samacsys", "written": ["modèle 3D X.stp", "empreinte MyLib:FPX", '
        '"symbole MyLib:X -> MyLib:FPX"], "skipped": []}\n', encoding="utf-8")
    (e,) = catalog.history_entries({"MyLib": lib})
    assert e.component.symbols == ["X"] and e.component.footprints == ["FPX"]
    assert e.source.label.startswith("SamacSys") and e.status == "Removed"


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
