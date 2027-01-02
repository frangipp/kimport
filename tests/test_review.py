"""Staged changes, review tree, conflict choices and one row per archive."""

import shutil
import zipfile
from pathlib import Path

import pytest

import fixtures as fx
from kimport.app.config import Config
from kimport.importing import catalog, restore, review
from kimport.importing.importer import Importer, import_archive
from kimport.kicad import items as ki
from kimport.kicad.sexpr import dumps, parse
from kimport.libraries.library import Component
from kimport.libraries.profile import LibraryProfile


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    (tmp_path / "project").mkdir()
    c = Config(project_dir=str(tmp_path / "project"))
    c.set_profile(LibraryProfile("A", str(tmp_path / "libA")))
    c.set_profile(LibraryProfile("B", str(tmp_path / "libB")))
    return c


@pytest.fixture
def dl(tmp_path):
    d = tmp_path / "downloads"
    d.mkdir()
    return d


def _changed_generic(dir_: Path) -> Path:
    """MYPART again, with a different symbol and footprint."""
    dir_.mkdir(exist_ok=True)
    z = dir_ / "MYPART.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("MYPART.kicad_sym", fx.sym("MYPART", "X:SOT-23-3").replace("IN", "VIN"))
        zf.writestr("SOT-23-3.kicad_mod", fx.fp("SOT-23-3", descr="other"))
    return z


def _stage(changes, lib, archive):
    plan = Importer(lib).analyze(archive)
    s = review.StagedImport(lib.name, plan, archive.name)
    changes.stage(s)
    return s


def _by_title(groups):
    return {g.title: g for g in groups}


def test_staged_import_writes_nothing_until_applied(cfg, dl):
    lib = cfg.library("A")
    changes = review.ChangeSet()
    s = _stage(changes, lib, fx.samacsys(dl))
    assert not lib.sym_file.exists()

    groups = review.build_review(lib, [], changes)
    (g,) = groups
    assert g.origin == review.STAGED and g.change == review.ADD
    assert {(p.kind, p.change) for p in g.parts} == {
        ("symbol", review.ADD), ("footprint", review.ADD), ("model", review.ADD)}
    assert review.totals(groups)[(review.ADD, "model")] == 1

    rep = review.apply_changes(Importer(lib), changes.imports_for("A"), {})
    assert rep.applied == [s] and not rep.errors
    assert lib.symbol_names() == ["TPS62130RGTR"]


def test_conflicts_need_a_choice_per_item(cfg, dl, tmp_path):
    lib = cfg.library("A")
    import_archive(fx.generic(dl), lib)
    changes = review.ChangeSet()
    s = _stage(changes, lib, _changed_generic(tmp_path / "other"))
    entries = catalog.history_entries(cfg.all_libraries())

    groups = review.build_review(lib, entries, changes)
    staged = groups[0]
    assert staged.change == review.CONFLICT and len(staged.conflicts) == 2
    assert review.unresolved(groups) == 2
    assert [g.title for g in review.filter_groups(groups, mode="conflicts")] == ["MYPART"]
    with pytest.raises(ValueError, match="conflicts to resolve"):
        review.apply_changes(Importer(lib), [s], {})

    sym = next(p for p in staged.conflicts if p.kind == "symbol")
    fp = next(p for p in staged.conflicts if p.kind == "footprint")
    sym.item.resolution = "rename"
    fp.item.resolution = "replace"
    groups = review.build_review(lib, entries, changes)
    staged, existing = groups[0], groups[1]
    assert review.unresolved(groups) == 0
    assert {p.kind: p.change for p in staged.parts} == {"symbol": review.RENAME,
                                                        "footprint": review.REPLACE}
    assert "MYPART_1" in next(p for p in staged.parts if p.kind == "symbol").note
    # The existing footprint shows that it will be overwritten.
    assert next(p for p in existing.parts if p.kind == "footprint").change == review.REPLACED

    rep = review.apply_changes(Importer(lib), [s], {})
    assert not rep.errors
    assert sorted(lib.symbol_names()) == ["MYPART", "MYPART_1"]
    assert lib.footprint_names() == ["SOT-23-3"]
    assert "other" in (lib.fp_dir / "SOT-23-3.kicad_mod").read_text()


def test_tree_marks_kimport_and_manual_components(cfg, dl):
    lib = cfg.library("A")
    import_archive(fx.samacsys(dl), lib)
    # Added by hand in KiCad: a symbol and a footprint that kimport never saw.
    hand = ki.top_symbols(parse(fx.sym("HANDMADE", "A:HAND_FP")))
    lib.write_symbols(hand, "20241209")
    (lib.fp_dir / "HAND_FP.kicad_mod").write_text(fx.fp("HAND_FP"))
    (lib.fp_dir / "LONELY.kicad_mod").write_text(fx.fp("LONELY"))

    groups = review.build_review(lib, catalog.history_entries(cfg.all_libraries()),
                                 review.ChangeSet())
    g = _by_title(groups)
    assert g["TPS62130RGTR"].origin == review.KIMPORT
    assert {p.kind for p in g["TPS62130RGTR"].parts} == {"symbol", "footprint", "model"}
    assert g["HANDMADE"].origin == review.MANUAL
    assert [(p.kind, p.name) for p in g["HANDMADE"].parts] == [("symbol", "HANDMADE"),
                                                               ("footprint", "HAND_FP")]
    assert g["LONELY"].origin == review.MANUAL
    assert [x.title for x in review.filter_groups(groups, mode="manual")] == ["HANDMADE", "LONELY"]
    assert [x.title for x in review.filter_groups(groups, "hand_fp")] == ["HANDMADE"]


def test_removal_of_selected_parts_only(cfg, dl):
    lib = cfg.library("A")
    import_archive(fx.samacsys(dl), lib)
    entries = catalog.history_entries(cfg.all_libraries())
    changes = review.ChangeSet()
    (g,) = review.build_review(lib, entries, changes)

    # Footprint unticked: its 3D model is still used, so it stays.
    comp = g.component
    comp.footprints = []
    changes.mark("A", g.key, comp)
    (g,) = review.build_review(lib, entries, changes)
    assert {p.kind: p.change for p in g.parts} == {
        "symbol": review.REMOVE, "footprint": review.UNCHANGED, "model": review.IN_USE}
    assert changes.count("A") == 1
    assert [x.title for x in review.filter_groups([g], mode="changes")] == ["TPS62130RGTR"]

    rep = review.apply_changes(Importer(lib), [], changes.removals["A"])
    assert lib.symbol_names() == [] and lib.footprint_names() == ["QFN50P300X300X100-17N"]
    assert (lib.model_dir / "TPS62130RGTR.step").is_file()
    assert rep.removed == ["symbol A:TPS62130RGTR"]


def test_removal_and_import_in_one_apply(cfg, dl, tmp_path):
    lib = cfg.library("A")
    import_archive(fx.generic(dl), lib)
    entries = catalog.history_entries(cfg.all_libraries())
    changes = review.ChangeSet()
    s = _stage(changes, lib, _changed_generic(tmp_path / "other"))
    existing = review.build_review(lib, entries, changes)[1]
    changes.mark("A", existing.key, existing.component)
    for item in s.plan.items:
        item.resolution = "rename"
    # Removed first: the conflicts disappear and the new version keeps its name.
    rep = review.apply_changes(Importer(lib), [s], changes.removals["A"])
    assert not rep.errors
    assert lib.symbol_names() == ["MYPART"]
    assert "VIN" in lib.sym_file.read_text()


def test_changeset_bookkeeping(cfg, dl):
    lib = cfg.library("A")
    changes = review.ChangeSet()
    s = _stage(changes, lib, fx.samacsys(dl))
    changes.mark("B", "x", Component(["S"]))
    assert changes.libraries() == ["A", "B"] and changes.count() == 2
    assert changes.is_staged("A", "LIB_TPS62130RGTR.zip", "TPS62130RGTR")
    changes.mark("B", "x", Component())       # nothing ticked: no removal
    assert changes.libraries() == ["A"]
    tmp = Path(s.plan._tmp.name)
    changes.unstage(s)
    assert not tmp.exists() and changes.count() == 0


def test_one_row_per_archive_with_several_libraries(cfg, dl):
    libs = cfg.all_libraries()
    z = fx.samacsys(dl)
    import_archive(z, libs["A"])
    import_archive(z, libs["B"])
    import_archive(fx.generic(dl), libs["A"])
    rows = catalog.archive_rows(catalog.history_entries(libs))
    assert [r.archive for r in rows] == ["LIB_TPS62130RGTR.zip", "MYPART.zip"]
    row = rows[0]
    assert row.libraries == ["A", "B"] and row.status == catalog.IMPORTED
    assert row.row()[3] == "A, B"
    row.staged.append("C")
    assert row.row()[3] == "A, B, → C" and row.status == catalog.STAGED

    # Archive gone: a new plan is copied from a library holding the component.
    z.unlink()
    plan = catalog.plan_for(row, Importer(cfg.library("B")), libs)
    assert plan.from_library == "A"
    plan.cleanup()


# --------------------------------------------------------------- derived symbols
def _derived(name, parent):
    return parse(f'(symbol "{name}" (extends "{parent}") (property "Value" "{name}" (at 0 0 0)))')


def test_parent_of_a_remaining_symbol_is_not_removed(cfg):
    """KiCad refuses to load a library with a symbol whose parent is missing."""
    lib = cfg.library("A")
    lib.write_symbols([*ki.top_symbols(parse(fx.sym("BASE"))), _derived("MID", "BASE"),
                       _derived("LEAF", "MID")], "20241209")
    changes = review.ChangeSet()
    groups = _by_title(review.build_review(lib, [], changes))
    for name in ("BASE", "MID"):
        changes.mark("A", groups[name].key, groups[name].component)
    groups = _by_title(review.build_review(lib, [], changes))
    assert {n: groups[n].parts[0].change for n in groups} == {
        "BASE": review.IN_USE, "MID": review.IN_USE, "LEAF": review.UNCHANGED}
    assert groups["BASE"].parts[0].note == "kept: parent of MID"
    review.apply_changes(Importer(lib), [], changes.removals["A"])
    assert lib.symbol_names() == ["BASE", "MID", "LEAF"]

    # With all its derived symbols, the parent goes too.
    assert len(lib.remove(Component(["BASE", "MID", "LEAF"]))) == 3
    assert lib.symbol_names() == []


def test_copy_of_a_derived_symbol_brings_its_parent(cfg):
    a, b = cfg.library("A"), cfg.library("B")
    a.write_symbols([*ki.top_symbols(parse(fx.sym("BASE"))), _derived("LEAF", "BASE")], "20241209")
    plan = Importer(b).plan_from_library(a, Component(["LEAF"]), "LEAF")
    assert [s.name for s in plan.symbols] == ["BASE", "LEAF"]


def test_what_was_removed_outside_kimport_is_missing(lib, dl):
    """Even if the history of the library began after."""
    import_archive(fx.generic(dl), lib)
    import_archive(fx.samacsys(dl), lib)
    shutil.rmtree(lib.meta_dir / "versions")               # imported by a former kimport
    (lib.fp_dir / "SOT-23-3.kicad_mod").unlink()

    def parts():
        groups = review.build_review(lib, catalog.history_entries({lib.name: lib}),
                                     review.ChangeSet())
        return {(p.kind, p.name): p.change for g in groups for p in g.parts}, groups

    changes, groups = parts()
    assert changes["footprint", "SOT-23-3"] == review.MISSING
    assert list(changes.values()).count(review.MISSING) == 1
    (group,) = [g for g in groups if g.change == review.MISSING]
    assert group.component.footprints == [] and not group.changed
    # What kimport removed is not missing.
    lib.remove(Component(footprints=["QFN50P300X300X100-17N"]))
    assert ("footprint", "QFN50P300X300X100-17N") not in parts()[0]
    # Imported again: nothing is missing any more.
    import_archive(fx.generic(dl), lib)
    assert parts()[0]["footprint", "SOT-23-3"] == review.UNCHANGED


def test_put_back_then_removed_outside_kimport(lib, dl):
    component = import_archive(fx.generic(dl), lib).component
    lib.remove(component)
    imp = Importer(lib)
    res = restore.undo(imp, lib.versions.all()[-1])
    review.apply_changes(imp, [review.StagedImport(lib.name, p) for p in res.plans], {})
    (lib.fp_dir / "SOT-23-3.kicad_mod").unlink()
    (group,) = review.build_review(lib, catalog.history_entries({lib.name: lib}),
                                   review.ChangeSet())
    assert group.change == review.MISSING


def _hand_made(lib):
    """A library that was there before kimport: a whole component, and a footprint alone."""
    lib.ensure()
    lib.write_symbols(ki.top_symbols(parse(fx.sym("HAND", f"{lib.name}:F"))), "20241209")
    lib.write_footprint(parse(fx.fp("F", "../libs/MyLib.3dshapes/F.step")), "F")
    lib.write_footprint(parse(fx.fp("ALONE")), "ALONE")
    (lib.model_dir / "F.step").write_text("model")
    lib.versions.keep_outside()


def _seen(lib):
    content = review.LibraryContent.read(lib)
    content.lost = review.Lost.read(lib)
    groups = review.build_review(lib, catalog.history_entries({lib.name: lib}),
                                 review.ChangeSet(), content)
    return {g.title: (g.change, [(p.kind, p.name) for p in g.parts if p.change == review.MISSING])
            for g in groups}, groups


def test_what_a_hand_made_component_has_lost(lib, dl):
    _hand_made(lib)
    whole = {"HAND": (review.UNCHANGED, []), "ALONE": (review.UNCHANGED, [])}
    assert _seen(lib)[0] == whole
    footprint, model = lib.fp_dir / "F.kicad_mod", lib.model_dir / "F.step"
    text = footprint.read_text()
    footprint.unlink()                                     # no version has this yet
    assert _seen(lib)[0]["HAND"] == (review.MISSING, [("footprint", "F")])
    lib.versions.keep_outside()
    model.unlink()
    lib.versions.keep_outside()
    import_archive(fx.generic(dl), lib)                    # it stays incomplete after an "Apply"
    assert _seen(lib)[0]["HAND"] == (review.MISSING, [("footprint", "F"), ("model", "F.step")])
    footprint.write_text(text)
    lib.versions.keep_outside()
    assert _seen(lib)[0]["HAND"] == (review.MISSING, [("model", "F.step")])
    model.write_text("model")
    assert _seen(lib)[0]["HAND"] == whole["HAND"]


def test_a_hand_made_component_removed_outside_kimport(lib, dl):
    """It is told until the next "Apply": it may be what the user wanted."""
    _hand_made(lib)
    import_archive(fx.generic(dl), lib)
    (lib.fp_dir / "ALONE.kicad_mod").unlink()
    lib.sym_file.write_text(dumps(ki.new_symbol_lib()))
    lib.versions.keep_outside()
    seen, groups = _seen(lib)
    assert seen == {"F": (review.MISSING, [("symbol", "HAND")]),
                    "ALONE": (review.MISSING, [("footprint", "ALONE")]),
                    "MYPART": (review.MISSING, [("symbol", "MYPART")])}
    alone = next(g for g in groups if g.title == "ALONE")
    assert not alone.component and alone.origin == review.MANUAL
    import_archive(fx.samacsys(dl), lib)
    seen = _seen(lib)[0]
    assert "ALONE" not in seen and seen["F"] == (review.UNCHANGED, [])


def test_what_kimport_removed_is_not_missing(lib):
    _hand_made(lib)
    lib.remove(Component(footprints=["F", "ALONE"]))
    assert _seen(lib)[0] == {"HAND": (review.UNCHANGED, []),
                             "F.step": (review.UNCHANGED, [])}


def test_an_imported_component_removed_whole(lib, dl):
    component = import_archive(fx.generic(dl), lib).component
    for f in component.footprints:
        (lib.fp_dir / f"{f}.kicad_mod").unlink()
    (lib.model_dir / "SOT-23-3.step").unlink()
    lib.sym_file.write_text(dumps(ki.new_symbol_lib()))
    ((title, (_, missing)),), (group,) = (lambda s, g: (s.items(), g))(*_seen(lib))
    assert title == "MYPART" and len(missing) == 3 and group.origin == review.KIMPORT


def test_a_shared_3d_model_is_shown_once(cfg, dl):
    lib = cfg.library("A")
    changes = review.ChangeSet()
    s = _stage(changes, lib, fx.three_sizes(dl))

    def models():
        (group, *_) = review.build_review(lib, [], changes)
        return [(p.name, p.change) for p in group.parts if p.kind == "model"]

    assert models() == [("F.step", review.ADD)]
    review.apply_changes(Importer(lib), [s], {})
    changes.unstage(s)
    (lib.model_dir / "F.step").write_text("another one")
    node = parse((lib.fp_dir / "F.kicad_mod").read_text(encoding="utf-8"))
    ki.set_property(node, "Value", "other")
    lib.begin()
    lib.write_footprint(node, "F")
    s = _stage(changes, lib, fx.three_sizes(dl))
    assert [f.name for f in s.plan.unresolved()] == ["F"]
    (group, *_) = review.build_review(lib, [], changes)
    assert [p.name for p in group.conflicts] == ["F"]     # the model is not a choice to make
