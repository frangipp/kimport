"""Settings: one clean library name everywhere, damaged file."""

import json
import zipfile
from pathlib import Path

import pytest

import fixtures as fx
from kimport import __version__, cli
from kimport.app.config import Config
from kimport.importing import catalog, review
from kimport.importing.importer import Importer, import_archive
from kimport.libraries.profile import LibraryProfile
from kimport.standard.rules import BUILT_IN, KIMPORT


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    monkeypatch.setenv("KIMPORT_CONFIG", str(tmp_path / "cfg" / "config.json"))
    (tmp_path / "project").mkdir()
    return Config.from_dict({"project_dir": str(tmp_path / "project"), "active": "My Lib",
                             "libraries": [{"name": "My Lib", "root": str(tmp_path / "libs")}]})


# --------------------------------------------------------------- library name with a space
def test_library_name_with_a_space_is_the_same_everywhere(cfg, tmp_path):
    assert cfg.active == "My_Lib" and cfg.names() == ["My_Lib"]
    assert list(cfg.all_libraries()) == [cfg.library().name] == ["My_Lib"]
    assert cfg.library("My Lib").name == "My_Lib"        # typed on the command line
    assert LibraryProfile("  ", "x").problems() == ["the library name is empty"]

    # A pending import shows up in the review.
    lib, changes = cfg.library(), review.ChangeSet()
    archive = fx.generic(tmp_path)
    changes.stage(review.StagedImport(cfg.active, Importer(lib).analyze(archive), archive.name))
    assert [g.origin for g in review.build_review(lib, [], changes)] == [review.STAGED]
    changes.discard_all()

    # "Forget" is recorded.
    import_archive(archive, lib)
    (entry,) = catalog.history_entries(cfg.all_libraries())
    catalog.forget(entry, cfg.all_libraries())
    assert catalog.history_entries(cfg.all_libraries()) == []


def test_command_line_accepts_a_name_with_a_space(cfg, tmp_path, capsys):
    root, project = str(tmp_path / "libs"), str(tmp_path / "project")
    assert cli.main(["setup", "--name", "My Lib", "--root", root, "--project", project]) == 0
    assert cli.main(["import", str(fx.generic(tmp_path)), "--lib", "My Lib"]) == 0
    capsys.readouterr()
    assert cli.main(["list", "--lib", "My Lib"]) == 0
    assert "MYPART" in capsys.readouterr().out
    assert cli.main(["use", "My Lib"]) == 0


# --------------------------------------------------------------- damaged settings
def test_missing_settings_are_not_a_problem(tmp_path):
    cfg = Config.load(tmp_path / "none.json")
    assert not cfg.configured and not cfg.problem


@pytest.mark.parametrize("damage", ['{"libraries": [', "[]", '{"libraries": [{"name": 5}]}'])
def test_damaged_settings_are_restored_and_reported(cfg, tmp_path, damage):
    path = tmp_path / "config.json"
    cfg.save(path)
    cfg.save(path)                                   # the first version is now the backup
    path.write_text(damage, encoding="utf-8")
    again = Config.load(path)
    assert again.names() == ["My_Lib"] and "restored" in again.problem
    (aside,) = tmp_path.glob("config.damaged-*.json")
    assert aside.read_text(encoding="utf-8") == damage
    assert not Config.load(path).problem             # reported once
    assert "problem" not in json.loads(path.read_text(encoding="utf-8"))


def test_damaged_settings_without_backup_are_kept_aside(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{", encoding="utf-8")
    cfg = Config.load(path)
    assert not cfg.configured and "damaged" in cfg.problem
    assert len(list(tmp_path.glob("config.damaged-*.json"))) == 1


# --------------------------------------------------------------- command line
def test_command_line_import_copy_remove(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    monkeypatch.setenv("KIMPORT_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setattr(cli, "find_kicad_cli", lambda explicit=None: None)
    (tmp_path / "project").mkdir()
    for name in ("B", "A"):
        assert cli.main(["setup", "--name", name, "--root", str(tmp_path / name),
                         "--project", str(tmp_path / "project")]) == 0
    libs = Config.load().all_libraries()
    archive = fx.generic(tmp_path)
    assert cli.main(["import", str(archive), "--dry-run"]) == 0
    assert libs["A"].symbol_names() == []
    assert cli.main(["import", str(archive)]) == 0

    # Same names, other content: the policy decides for every conflict.
    other = tmp_path / "other"
    other.mkdir()
    with zipfile.ZipFile(other / "MYPART.zip", "w") as z:
        z.writestr("MYPART.kicad_sym", fx.sym("MYPART", "X:SOT-23-3").replace("IN", "VIN"))
        z.writestr("SOT-23-3.kicad_mod", fx.fp("SOT-23-3", descr="other"))
    assert cli.main(["import", str(other / "MYPART.zip"), "--policy", "skip"]) == 0
    assert "VIN" not in libs["A"].sym_file.read_text()
    assert cli.main(["import", str(other / "MYPART.zip"), "--policy", "rename"]) == 0
    assert libs["A"].symbol_names() == ["MYPART", "MYPART_1"]

    assert cli.main(["copy", "MYPART", "--to", "B"]) == 0
    assert libs["B"].symbol_names() == ["MYPART_1"]
    capsys.readouterr()
    assert cli.main(["remove", "MYPART_1"]) == 0
    assert "symbol A:MYPART_1" in capsys.readouterr().out
    assert libs["A"].symbol_names() == ["MYPART"]


def test_rules_of_a_library_become_a_configuration():
    """Up to 0.8, each library had its own list of rules."""
    cfg = Config.from_dict({"libraries": [
        {"name": "A", "root": "x", "standardize": {"arrows": False}},
        {"name": "B", "root": "y", "standardize": {"merge_pins": True}}, {"name": "C", "root": "z"}]})
    assert [p.standard for p in cfg.libraries] == ["A", KIMPORT, KIMPORT]
    assert cfg.standard(cfg.profile("A")) == {**BUILT_IN[KIMPORT], "arrows": False}
    cfg.libraries[1].standard = "gone"
    assert cfg.standard(cfg.libraries[1]) == BUILT_IN[KIMPORT]


def test_config_migrates_v01_format(tmp_path):
    cfg = Config.from_dict({"library_root": "/x/lib", "library_name": "MyLib",
                            "path_var": "MYLIB_DIR", "policy": "rename"})
    assert cfg.active == "MyLib" and cfg.libraries[0].root == "/x/lib"
    assert cfg.policy == "rename" and cfg.configured
    path = tmp_path / "c.json"
    cfg.save(path)
    again = Config.load(path)
    assert again.libraries == cfg.libraries and "path_var" not in path.read_text()


def test_same_version_everywhere():
    root = Path(__file__).resolve().parents[1]
    project = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert f'\nversion = "{__version__}"\n' in project
    assert f"\nVersion {__version__}, " in (root / "README.md").read_text(encoding="utf-8")


# --------------------------------------------------------------- one list of libraries per project
def test_each_project_has_its_libraries(cfg, tmp_path):
    path, a, b = tmp_path / "config.json", cfg.project_dir, str(tmp_path / "other")
    cfg.open_project(b)
    assert cfg.project_dir == b and not cfg.configured and cfg.names() == []
    cfg.set_profile(LibraryProfile("Parts", str(tmp_path / "parts")))
    cfg.save(path)

    again = Config.load(path)
    assert again.names() == ["Parts"] and again.active == "Parts"
    again.open_project(a + "/")                      # the same folder, written another way
    assert again.names() == ["My_Lib"] and again.active == "My_Lib"
    assert [p.name for p in again.every_profile()] == ["My_Lib", "Parts"]


def test_libraries_without_a_project_go_with_the_first_one(cfg, tmp_path):
    cfg.project_dir = ""
    cfg.open_project(str(tmp_path / "a"))
    assert cfg.names() == ["My_Lib"]
    cfg.open_project(str(tmp_path / "b"))
    assert cfg.names() == []


def test_two_windows_on_two_projects(cfg, tmp_path):
    """Each one writes the whole file: what the other has added is kept."""
    path, a, b = tmp_path / "config.json", cfg.project_dir, str(tmp_path / "b")
    cfg.save(path)
    first, second = Config.load(path), Config.load(path)
    second.open_project(b)
    for name in "One", "Two":
        second.set_profile(LibraryProfile(name, str(tmp_path / name)))
        second.save(path)
        first.save(path)
    after = Config.load(path)
    assert after.project_dir == a and after.names() == ["My_Lib"]
    after.open_project(b)
    assert after.names() == ["One", "Two"]


def test_library_of_a_former_version_keeps_its_3d_folder(cfg):
    assert cfg.library().model_dir.name == "My_Lib3D"        # not written in the first settings
    assert LibraryProfile("New").layout()["models"] == "New.3dshapes"
