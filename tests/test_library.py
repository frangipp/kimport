"""Layout of a library, moving and deleting its files."""

from pathlib import Path

import pytest

import fixtures as fx
from kimport.importing.importer import import_archive
from kimport.kicad import items as ki
from kimport.kicad.sexpr import parse_file
from kimport.libraries.library import Component, Library
from kimport.libraries.profile import LibraryProfile, display_path, expand_path, layout_tree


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
    assert str(ki.footprint_models(fpn)[0][1]) == "../libs/3d/TPS62130RGTR.step"
    assert new.history()[-1]["library"] == "Parts"


def test_relink_converts_old_absolute_paths(lib, dl):
    import_archive(fx.generic(dl), lib)
    path = lib.fp_dir / "SOT-23-3.kicad_mod"
    absolute = (lib.model_dir / "SOT-23-3.step").as_posix()
    path.write_text(path.read_text().replace("../libs/MyLib.3dshapes/SOT-23-3.step", absolute))
    assert lib.relink_models() == 1
    assert '"../libs/MyLib.3dshapes/SOT-23-3.step"' in path.read_text()
    assert lib.relink_models() == 0


def test_remove_component_keeps_shared_model(lib, dl):
    import_archive(fx.generic(dl), lib)
    res = import_archive(fx.samacsys(dl), lib)
    removed = lib.remove(res.component)
    assert "symbol MyLib:TPS62130RGTR" in removed
    assert lib.symbol_names() == ["MYPART"]
    assert lib.footprint_names() == ["SOT-23-3"]
    assert not (lib.model_dir / "TPS62130RGTR.step").exists()
    version = lib.versions.all()[-1]
    assert version.text == "Removal of TPS62130RGTR"
    assert ("footprint", "QFN50P300X300X100-17N") in version.before
    # A model still used by another footprint is not deleted.
    lib.remove(Component(models=["SOT-23-3.step"]))
    assert (lib.model_dir / "SOT-23-3.step").exists()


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
    # Only library in the folder: everything goes, empty folders included (except .kimport).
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
    lib.delete_files()
    assert (proj / "project.kicad_pcb").read_text() == "do not delete"
    assert list((proj / ".kimport" / "versions" / "objects").iterdir())
    assert list((proj / ".kimport" / "trash").rglob("A.jsonl"))
    assert not lib.sym_file.exists() and not lib.fp_dir.exists()


def test_layout_tree_is_sorted_and_relative_to_project(tmp_path):
    w = tmp_path / "w"
    assert layout_tree(LibraryProfile("Lib", str(w / "libs")), w / "proj") == [
        "${KIPRJMOD}/../libs/", "├── .kimport/", "├── Lib.3dshapes/", "├── Lib.pretty/",
        "└── Lib.kicad_sym"]
    x = tmp_path / "x"
    nested = LibraryProfile("Lib", str(x), symbols="sym/{name}.kicad_sym",
                            footprints="cad/{name}.pretty", models="cad/3d")
    assert layout_tree(nested) == [x.as_posix() + "/", "├── .kimport/", "├── cad/", "│   ├── 3d/",
                                   "│   └── Lib.pretty/", "└── sym/", "    └── Lib.kicad_sym"]


def test_display_and_expand_paths(tmp_path):
    w = tmp_path / "w"
    proj, libs = w / "proj", w / "libs"
    assert display_path(proj, proj) == "${KIPRJMOD}"
    assert display_path(libs / "a", proj) == "${KIPRJMOD}/../libs/a"
    assert display_path(libs, None) == libs.as_posix()
    assert Path(expand_path("${KIPRJMOD}/../libs", proj)) == libs
    other = str(tmp_path / "abs" / "x")
    assert expand_path(other, proj) == other


def test_a_model_written_in_another_case_gets_the_name_asked(lib, tmp_path):
    """Windows takes part.STEP for part.step: the file kept its old name."""
    source = tmp_path / "source.STEP"
    source.write_text("solid")
    lib.begin()
    (lib.model_dir / "part.STEP").write_text("solid")
    assert lib.add_model(source, "part.step", overwrite=False).name == "part.step"
    assert "part.step" in [p.name for p in lib.model_dir.iterdir()]
