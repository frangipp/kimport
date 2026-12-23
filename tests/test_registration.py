"""Library tables and favourites of KiCad."""

import json

import pytest

from kimport.kicad.tables import LibTable
from kimport.libraries import registration
from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile


def test_register_in_global_lib_tables(lib, tmp_path):
    cfg = tmp_path / "kicadcfg" / "10.0"
    cfg.mkdir(parents=True)
    original = (
        '(sym_lib_table\n  (version 7)\n  (lib (name "Device")(type "KiCad")'
        '(uri "${KICAD10_SYMBOL_DIR}/Device.kicad_sym")(options "")(descr ""))\n)\n')
    (cfg / "sym-lib-table").write_text(original)
    (cfg / "fp-lib-table").write_text("(fp_lib_table\n  (version 7)\n)\n")
    assert registration.register(lib, "global") == {
        "sym-lib-table": "added", "fp-lib-table": "added"}
    assert registration.register(lib, "global") == {
        "sym-lib-table": "already present", "fp-lib-table": "already present"}
    t = LibTable(cfg / "sym-lib-table", "sym_lib_table")
    assert t.names() == ["Device", "MyLib"]
    text = (cfg / "sym-lib-table").read_text()
    assert f'(uri "{(lib.root / "MyLib.kicad_sym").as_posix()}")' in text
    assert (cfg / "sym-lib-table.kimport-bak").read_text() == original


def test_register_requires_existing_tables(lib, tmp_path):
    with pytest.raises(FileNotFoundError):
        registration.register(lib, "global", tmp_path / "nowhere")


def test_register_in_project_tables_by_default(lib):
    res = registration.register(lib)
    assert res == {"sym-lib-table": "added", "fp-lib-table": "added"}
    text = (lib.project_dir / "sym-lib-table").read_text()
    assert text.startswith("(sym_lib_table\n  (version 7)")
    assert '(uri "${KIPRJMOD}/../libs/MyLib.kicad_sym")' in text
    assert '${KIPRJMOD}/../libs/MyLib.pretty' in (lib.project_dir / "fp-lib-table").read_text()
    # New layout: the existing entry is updated, not duplicated.
    lib2 = Library(LibraryProfile("MyLib", str(lib.root), symbols="sym/{name}.kicad_sym"),
                   lib.project_dir)
    assert registration.register(lib2)["sym-lib-table"] == "updated"
    assert LibTable(lib.project_dir / "sym-lib-table", "sym_lib_table").names() == ["MyLib"]
    registration.unregister(lib2)
    assert LibTable(lib.project_dir / "sym-lib-table", "sym_lib_table").names() == []


def test_project_registration_needs_a_project(tmp_path):
    lib = Library(LibraryProfile("L", str(tmp_path / "b")))
    with pytest.raises(ValueError, match="project"):
        registration.register(lib)


def test_is_registered(lib):
    assert not registration.is_registered(lib)
    registration.register(lib)
    assert registration.is_registered(lib)
    moved = Library(LibraryProfile("MyLib", str(lib.root), footprints="fp/{name}.pretty"),
                    lib.project_dir)
    assert not registration.is_registered(moved)  # different address: needs updating


def test_library_pinned_as_favorite(lib, tmp_path):
    pro = lib.project_dir / "project.kicad_pro"
    pro.write_text(json.dumps({"board": {}, "libraries": {"pinned_symbol_libs": ["Device"],
                                                          "pinned_footprint_libs": []}}))
    assert registration.register(lib)["favorite"] == "added"
    data = json.loads(pro.read_text())
    assert data["libraries"] == {"pinned_symbol_libs": ["Device", "MyLib"],
                                 "pinned_footprint_libs": ["MyLib"]}
    assert data["board"] == {} and registration.is_registered(lib)
    assert registration.register(lib)["favorite"] == "already present"
    # KiCad rewrote the .kicad_pro without the favourite: it must be put back.
    pro.write_text(json.dumps({"libraries": {}}))
    assert not registration.is_registered(lib)
    registration.register(lib)
    registration.unregister(lib)
    assert json.loads(pro.read_text())["libraries"]["pinned_symbol_libs"] == []
    assert LibTable(lib.project_dir / "fp-lib-table", "fp_lib_table").names() == []


def test_global_favorite_in_kicad_common(lib, tmp_path):
    cfg = tmp_path / "kicadcfg" / "10.0"
    cfg.mkdir(parents=True)
    for t in ("sym_lib_table", "fp_lib_table"):
        (cfg / t.replace("_", "-")).write_text(f"({t}\n  (version 7)\n)\n")
    (cfg / "kicad_common.json").write_text(json.dumps({"session": {}}))
    assert registration.register(lib, "global")["favorite"] == "added"
    s = json.loads((cfg / "kicad_common.json").read_text())["session"]
    assert s["pinned_symbol_libs"] == ["MyLib"] and s["pinned_fp_libs"] == ["MyLib"]


def test_sync_kicad_follows_profile(lib, tmp_path):
    cfg = tmp_path / "kicadcfg" / "10.0"
    cfg.mkdir(parents=True)
    for t in ("sym_lib_table", "fp_lib_table"):
        (cfg / t.replace("_", "-")).write_text(f"({t}\n  (version 7)\n)\n")
    names = lambda d: LibTable(d / "fp-lib-table", "fp_lib_table").names()  # noqa: E731
    registration.sync_kicad(lib)
    assert names(lib.project_dir) == ["MyLib"] and names(cfg) == []
    assert registration.is_registered(lib)
    lib.profile.scope = "global"
    registration.sync_kicad(lib)
    assert names(lib.project_dir) == [] and names(cfg) == ["MyLib"]
    assert registration.is_registered(lib)
    lib.profile.kicad = False
    registration.sync_kicad(lib)
    assert names(cfg) == []
