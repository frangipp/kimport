"""Finding the libraries that the user has: how they are arranged, and what adding them changes."""

import json
from pathlib import Path

import pytest

from kimport.app.config import Config
from kimport.app.settings import SettingsEdit
from kimport.importing.importer import import_archive
from kimport.kicad import items as ki
from kimport.kicad.sexpr import parse_file
from kimport.kicad.tables import LibTable
from kimport.libraries import detect as detection
from kimport.libraries.detect import detect
from kimport.libraries.profile import BY_TYPE, SIDE_BY_SIDE

import fixtures as fx


@pytest.fixture
def disk(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    monkeypatch.setenv("KIMPORT_CONFIG", str(tmp_path / "config.json"))
    (tmp_path / "kicadcfg" / "10.0").mkdir(parents=True)
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "p.kicad_pro").write_text("{}")
    return tmp_path


def _symbols(path: Path, links="Lib", names=("R1", "R2")):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('(kicad_symbol_lib (version 20241209) (generator "x")\n' + "".join(
        f'(symbol "{n}" (property "Footprint" "{links}:{n}" (at 0 0 0)) (symbol "{n}_0_1") '
        f'(symbol "{n}_1_1"))\n' for n in names) + ")\n")


def _footprints(path: Path, models="", names=("R1", "R2")):
    path.mkdir(parents=True)
    for n in names:
        model = f'(model "{models}/{n}.step" (offset (xyz 0 0 0)))' if models else ""
        (path / f"{n}.kicad_mod").write_text(
            f'(footprint "{n}" (version 20241229) (generator "x") (layer "F.Cu") {model})')


def _models(path: Path, names=("R1", "R2")):
    path.mkdir(parents=True)
    for n in names:
        (path / f"{n}.step").write_text(f"model {n}")


def _table(folder: Path, kind: str, *rows):
    (folder / f"{kind}-lib-table").write_text(f"({kind}_lib_table (version 7)\n" + "".join(
        f'(lib (name "{n}")(type "{t}")(uri "{u}")(options "")(descr ""))\n'
        for n, t, u in rows) + ")\n")


def _variables(disk, **values):
    (disk / "kicadcfg" / "10.0" / "kicad_common.json").write_text(
        json.dumps({"environment": {"vars": values}, "session": {}}))


def _snapshot(folder: Path):
    return {p: p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and ".kimport" not in p.parts}


@pytest.mark.parametrize("symbols, footprints, models, layout, kept", [
    ("Lib.kicad_sym", "Lib.pretty", "Lib.3dshapes", SIDE_BY_SIDE, "{name}.3dshapes"),
    ("Lib.kicad_sym", "Lib.pretty", "Lib3D", "", "{name}3D"),
    ("symbols/Lib.kicad_sym", "footprints/Lib.pretty", "3dmodels/Lib.3dshapes", BY_TYPE,
     "3dmodels/{name}.3dshapes"),
    ("symbols/Lib.kicad_sym", "footprints/Lib.pretty", "3dmodels", "", "3dmodels"),
    ("Lib.kicad_sym", "Lib.pretty", "packages3d", "", "packages3d"),
])
@pytest.mark.parametrize("paths", ["project", "nowhere"])
def test_usual_layouts(disk, symbols, footprints, models, layout, kept, paths):
    """Found from the 3D paths of the footprints, or from the names of the folders."""
    libs = disk / "libs"
    _symbols(libs / symbols)
    _footprints(libs / footprints, f"../libs/{models}" if paths == "project" else "${GONE}/x")
    _models(libs / models)
    (lib,) = detect(disk / "project", libs)
    assert (lib.symbol_count, lib.footprint_count, lib.refused) == (2, 2, "")
    assert Path(lib.profile.root) == libs and lib.profile.models == kept
    assert lib.profile.layout_name() == layout and not lib.profile.problems()
    assert [("of 2 footprint(s), out of 2," in n) for n in lib.notes] == (
        [] if paths == "project" else [True])


def test_several_libraries_in_a_folder(disk):
    libs = disk / "libs"
    for name in ("A", "B"):
        _symbols(libs / f"{name}.kicad_sym", name)
        _footprints(libs / f"{name}.pretty", "../libs/3d")
    _models(libs / "3d")
    _symbols(libs / ".git" / "Old.kicad_sym")
    _symbols(libs / "C.kicad_sym", "B")
    a, b, c = detect(disk / "project", libs)
    assert (a.name, b.name) == ("A", "B") and not a.notes + b.notes
    assert "B.pretty" in c.refused and c.profile is None


def test_files_with_different_names(disk):
    """The name of the library is the one that the symbols use."""
    _symbols(disk / "libs" / "Schematic.kicad_sym", "Mine")
    _footprints(disk / "libs" / "Board.pretty")
    (lib,) = detect(disk / "project", disk / "libs")
    assert lib.name == lib.profile.name == "Mine"
    assert (lib.profile.symbols, lib.profile.footprints) == ("Schematic.kicad_sym", "Board.pretty")
    assert "taken as one library" in lib.notes[0] and "no 3D model" in lib.notes[1]


def test_a_part_may_be_missing(disk):
    _footprints(disk / "libs" / "footprints" / "Lib.pretty")
    (lib,) = detect(disk / "project", disk / "libs")
    assert Path(lib.profile.root) == disk / "libs" and lib.profile.layout_name() == BY_TYPE
    assert any("no symbol file: Lib.kicad_sym" in n for n in lib.notes)


def test_models_that_cannot_be_used(disk):
    """Inside the footprint folder, or next to the files of the library: kimport uses another
    folder, and says so."""
    _symbols(disk / "libs" / "Lib.kicad_sym")
    _footprints(disk / "libs" / "Lib.pretty", "../libs/Lib.pretty/3d")
    _models(disk / "libs" / "Lib.pretty" / "3d")
    (lib,) = detect(disk / "project", disk / "libs")
    assert lib.profile.models == "{name}.3dshapes" and "cannot use yet" in lib.notes[0]


def test_tables_of_kicad(disk):
    _variables(disk, MYLIBS=str(disk / "libs"), SYMS="${MYLIBS}/symbols")
    libs = disk / "libs"
    _symbols(libs / "symbols" / "Power.kicad_sym", "Power Parts")
    _footprints(libs / "footprints" / "Power.pretty", "${MYLIBS}/3d")
    _models(libs / "3d")
    _symbols(disk / "project" / "lib" / "Own.kicad_sym", "Own")
    _footprints(disk / "project" / "lib" / "Own.pretty", "${KIPRJMOD}/lib/3d")
    _models(disk / "project" / "lib" / "3d")
    _symbols(libs / "Split.kicad_sym", "Shapes")
    _footprints(libs / "Shapes.pretty")
    config = disk / "kicadcfg" / "10.0"
    _table(config, "sym",
           ("KiCad", "Table", "${KICAD10_TEMPLATE_DIR}/sym-lib-table"),
           ("Team", "Table", (disk / "team.table").as_posix()), ("Me", "Table", (config / "sym-lib-table").as_posix()),
           ("Device", "KiCad", "${KICAD10_SYMBOL_DIR}/Device.kicad_sym"),
           ("PCM_Chips", "KiCad", "${KICAD10_3RD_PARTY}/symbols/com_x/Chips.kicad_sym"),
           ("Split", "KiCad", "${MYLIBS}/Split.kicad_sym"), ("Base", "Database", "x.kicad_dbl"),
           ("Gone", "KiCad", "${NOWHERE}/Gone.kicad_sym"))
    (disk / "team.table").write_text(
        '(sym_lib_table (lib (name "Power Parts")(type "KiCad")(uri "${SYMS}/Power.kicad_sym")))')
    _table(config, "fp", ("Power Parts", "KiCad", "${MYLIBS}/footprints/Power.pretty"),
           ("Shapes", "KiCad", "${MYLIBS}/Shapes.pretty"))
    _table(disk / "project", "sym", ("Own", "KiCad", "${KIPRJMOD}/lib/Own.kicad_sym"))
    _table(disk / "project", "fp", ("Own", "KiCad", "${KIPRJMOD}/lib/Own.pretty"))

    found = {f.name: f for f in detect(disk / "project")}
    assert set(found) == {"Own", "Power Parts", "Shapes", "Split", "Base", "Gone"}
    own, power = found["Own"].profile, found["Power Parts"].profile
    assert (own.scope, power.scope) == ("project", "global") and not power.favorite
    assert power.name == "Power Parts" and power.model_path == "${MYLIBS}/3d"
    assert own.model_path == "${KIPRJMOD}/lib/3d" and not found["Own"].notes
    assert "in the library Shapes" in found["Split"].refused
    assert "Database" in found["Base"].refused and "NOWHERE" in found["Gone"].refused
    # A folder shows its libraries only, as they are in KiCad.
    assert {f.name for f in detect(disk / "project", disk / "libs")} == {
        "Power Parts", "Shapes", "Split"}


def test_adding_a_library_changes_none_of_its_files(disk):
    """Nor its entries in KiCad. A new component then follows its way to write the 3D paths."""
    _variables(disk, MYLIBS=str(disk / "libs"))
    libs, config = disk / "libs", disk / "kicadcfg" / "10.0"
    _symbols(libs / "symbols" / "Power.kicad_sym", "Power Parts")
    _footprints(libs / "footprints" / "Power.pretty", "${MYLIBS}/3d")
    _models(libs / "3d")
    _table(config, "sym", ("Power Parts", "KiCad", "${MYLIBS}/symbols/Power.kicad_sym"))
    _table(config, "fp", ("Power Parts", "KiCad", "${MYLIBS}/footprints/Power.pretty"))
    before = _snapshot(libs), _snapshot(config)

    edit = SettingsEdit(Config(project_dir=str(disk / "project")))
    edit.add(detect(disk / "project")[0].profile)
    edit.cfg.active = "Power Parts"
    assert edit.errors() == [] and edit.to_relink() == {}
    assert not edit.apply().tables_changed
    SettingsEdit(Config.load()).apply()                   # saved again later
    assert (_snapshot(libs), _snapshot(config)) == before
    assert not (disk / "project" / "sym-lib-table").exists()

    cfg = Config.load()
    assert cfg.active == "Power Parts" == cfg.library("Power_Parts").name
    import_archive(fx.samacsys(disk), cfg.library())
    (new,) = [parse_file(p) for p in (libs / "footprints" / "Power.pretty").iterdir()
              if p not in before[0]]
    assert str(ki.footprint_models(new)[0][1]) == "${MYLIBS}/3d/TPS62130RGTR.step"
    after = _snapshot(libs)
    assert all(after[p] == data for p, data in before[0].items() if p.suffix == ".kicad_mod")

    # Another name: the entries of the user would lead nowhere, kimport replaces them.
    edit = SettingsEdit(cfg)
    edit.cfg.libraries[0].name = "Power"
    edit.choose_active("Power Parts", "")
    edit.apply(move=edit.to_move())
    assert LibTable(config / "sym-lib-table", "sym_lib_table").names() == ["Power"]


def test_lost_models_are_corrected_only_if_asked(disk):
    libs = disk / "libs"
    _symbols(libs / "Lib.kicad_sym")
    _footprints(libs / "Lib.pretty", "../elsewhere/Lib3D")
    _models(libs / "Lib3D")
    path = libs / "Lib.pretty" / "R1.kicad_mod"
    for relink, expected in ((), "../elsewhere/Lib3D/R1.step"), (["Lib"], "../libs/Lib3D/R1.step"):
        edit = SettingsEdit(Config(project_dir=str(disk / "project")))
        edit.add(detect(disk / "project", libs)[0].profile)
        assert edit.to_relink() == {"Lib": 2}
        edit.apply(relink=relink)
        assert str(ki.footprint_models(parse_file(path))[0][1]) == expected


def test_a_moved_3d_folder_has_new_paths(disk):
    _variables(disk, MYLIBS=str(disk / "libs"))
    libs = disk / "libs"
    _symbols(libs / "Lib.kicad_sym")
    _footprints(libs / "Lib.pretty", "${MYLIBS}/3d")
    _models(libs / "3d")
    edit = SettingsEdit(Config(project_dir=str(disk / "project")))
    edit.add(detect(disk / "project", libs)[0].profile)
    edit.apply()
    edit = SettingsEdit(Config.load())
    edit.cfg.libraries[0].models = "models"
    edit.apply(move=edit.to_move())
    fp = parse_file(libs / "Lib.pretty" / "R1.kicad_mod")
    assert str(ki.footprint_models(fp)[0][1]) == "../libs/models/R1.step"


def test_folders_that_cannot_be_searched(disk, monkeypatch):
    with pytest.raises(ValueError, match="not found"):
        detect(None, disk / "nowhere")
    monkeypatch.setattr(detection, "MAX_FILES", 1)
    _models(disk / "libs")
    with pytest.raises(ValueError, match="more than 1 files"):
        detect(None, disk / "libs")


def test_one_file_per_symbol_is_refused(disk):
    _symbols(disk / "libs" / "Lib.kicad_symdir" / "R1.kicad_sym")
    _footprints(disk / "libs" / "Lib.pretty")
    (lib,) = detect(None, disk / "libs")
    assert "kicad_symdir" in lib.refused
