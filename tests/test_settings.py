"""Saving the settings: renames, moves, deletions and KiCad registration."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as fx  # noqa: E402
from kimport.app.config import Config  # noqa: E402
from kimport.app.settings import SettingsEdit  # noqa: E402
from kimport.importing.importer import import_archive  # noqa: E402
from kimport.kicad import items as ki  # noqa: E402
from kimport.kicad.tables import LibTable  # noqa: E402
from kimport.libraries.profile import LibraryProfile  # noqa: E402


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    """Libraries A and B saved in the same folder, with one component each."""
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    monkeypatch.setenv("KIMPORT_CONFIG", str(tmp_path / "config.json"))
    (tmp_path / "project").mkdir()
    edit = SettingsEdit(Config(project_dir=str(tmp_path / "project")))
    for name in ("A", "B"):
        edit.add(LibraryProfile(name, str(tmp_path / "libs"), models="3d"))
    edit.cfg.active = "A"
    assert edit.errors() == [] and edit.to_move() == []
    assert edit.apply().tables_changed
    cfg = Config.load()
    import_archive(fx.samacsys(tmp_path), cfg.library("A"))
    import_archive(fx.generic(tmp_path), cfg.library("B"))
    return cfg


def _tables(cfg):
    return LibTable(cfg.project / "sym-lib-table", "sym_lib_table").names()


def _change(edit, i, **values):
    edit.cfg.libraries[i] = replace(edit.cfg.libraries[i], **values)


def test_no_change(cfg):
    report = SettingsEdit(cfg).apply()
    assert report.text == "No change." and not report.tables_changed


def test_rename_and_move(cfg):
    edit = SettingsEdit(cfg)
    _change(edit, 0, name="Parts", models="parts3d")
    edit.choose_active("A", fallback="B")
    assert edit.to_move() == ["Parts"]
    assert edit.apply(move=["Parts"]).tables_changed
    after = Config.load()
    lib = after.library()
    assert lib.name == "Parts"
    (symbol,) = ki.top_symbols(lib.load_symbols())
    assert ki.get_property(symbol, "Footprint").startswith("Parts:")
    assert sorted(_tables(after)) == ["B", "Parts"]
    # The 3D folder was shared: B keeps its models.
    assert (lib.model_dir / "TPS62130RGTR.stp").is_file()
    assert (after.library("B").model_dir / "SOT-23-3.step").is_file()


def test_files_can_stay_where_they_are(cfg):
    edit = SettingsEdit(cfg)
    old = edit.original(0)
    _change(edit, 0, symbols="sym/{name}.kicad_sym")
    edit.apply(move=[])
    assert old.sym_file.is_file() and Config.load().library("A").symbol_names() == []


def test_nothing_is_written_when_a_move_is_impossible(cfg):
    edit = SettingsEdit(cfg)
    b = edit.original(1)
    edit.delete(1, files_too=True)
    _change(edit, 0, footprints="taken.pretty")
    (cfg.library("A").root / "taken.pretty").mkdir()
    with pytest.raises(FileExistsError):
        edit.apply(move=["A"])
    assert b.symbol_names() == ["MYPART"] and Config.load().names() == ["A", "B"]


@pytest.mark.parametrize("files_too", [True, False])
def test_delete(cfg, files_too):
    edit = SettingsEdit(cfg)
    b = edit.original(1)
    edit.delete(1, files_too)
    edit.apply()
    after = Config.load()
    assert after.names() == ["A"]
    assert b.sym_file.exists() is not files_too
    assert ("B" in _tables(after)) is not files_too
    assert after.library("A").symbol_names() == ["TPS62130RGTR"]
    assert (after.library("A").model_dir / "TPS62130RGTR.stp").is_file()   # shared folder kept


def test_errors(tmp_path):
    edit = SettingsEdit(Config())
    edit.add(LibraryProfile("A", str(tmp_path)))
    edit.add(LibraryProfile("a", "", kicad=False))
    text = "\n".join(edit.errors())
    assert "A: choose the project folder" in text
    assert "a: no library folder" in text and "same name" in text
