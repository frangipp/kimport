"""Undo a change, or go back to a version of the library."""

import random
import zipfile

import pytest

import fixtures as fx
from kimport.app.config import Config
from kimport.importing import catalog, restore, review
from kimport.importing.importer import Importer, import_archive
from kimport.kicad import items as ki
from kimport.kicad.sexpr import QStr, parse, parse_file
from kimport.libraries.library import Component


def _other_version(folder, ref="MYPART", text="other"):
    """The archive of ``fixtures.generic``, with everything different."""
    folder.mkdir(exist_ok=True)
    path = folder / f"{ref}.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{ref}.kicad_sym", fx.sym(ref, "X:SOT-23-3").replace("IN", "V" + text))
        z.writestr("SOT-23-3.kicad_mod", fx.fp("SOT-23-3", descr=text))
        z.writestr("SOT-23-3.step", fx.step(text))
    return path


def _apply(lib, res, policy=None):
    """What the window does, without the choices."""
    for plan in res.plans:
        if policy:
            plan.resolve(policy)
    report = review.apply_changes(
        Importer(lib), [review.StagedImport(lib.name, p, p.archive.name) for p in res.plans],
        {"": res.removed} if res.removed else {})
    assert report.errors == []
    return report


def _undo(lib, version, only=None):
    return restore.undo(Importer(lib), version, only)


def test_undo_a_removal(lib, dl):
    import_archive(fx.generic(dl), lib)
    component = import_archive(fx.samacsys(dl), lib).component
    before = lib.versions.now()
    lib.remove(component)
    res = _undo(lib, lib.versions.all()[-1])
    (plan,) = res.plans
    assert (plan.reference, plan.from_version, len(plan.items)) == ("TPS62130RGTR", "version 3", 3)
    assert not res.removed and not plan.unresolved()
    report = _apply(lib, res)
    assert lib.versions.now() == before
    assert "TPS62130RGTR restored into MyLib" in report.text()
    assert report.version.text == "Back from version 3: TPS62130RGTR"
    assert lib.history()[-1]["action"] == "restore"
    entries = catalog.history_entries({"MyLib": lib})         # the list of imports finds it
    assert [(e.reference, e.status) for e in entries] == [
        ("MYPART", catalog.IMPORTED), ("TPS62130RGTR", catalog.IMPORTED)]


def test_undo_an_import_that_added(lib, dl):
    import_archive(fx.generic(dl), lib)
    before = lib.versions.now()
    import_archive(fx.samacsys(dl), lib)
    res = _undo(lib, lib.versions.all()[-1])
    assert res.plans == [] and res.removed.symbols == ["TPS62130RGTR"]
    assert _apply(lib, res).version.text == "Removal of TPS62130RGTR"
    assert lib.versions.now() == before


def test_undo_an_import_that_replaced_keeps_what_came_later(lib, dl, tmp_path):
    import_archive(fx.generic(dl), lib)
    old = lib.versions.now()
    import_archive(_other_version(tmp_path / "new"), lib)
    replaced = lib.versions.all()[-1]
    import_archive(fx.samacsys(dl), lib)
    late = lib.versions.now()
    res = _undo(lib, replaced)
    # The version that is replaced is in the history: there is nothing to ask.
    assert all(i.resolution == "replace" for p in res.plans for i in p.items)
    _apply(lib, res)
    assert lib.versions.now() == {**late, **old}
    _apply(lib, _undo(lib, lib.versions.all()[-1]))           # an undo can be undone
    assert lib.versions.now() == late


def test_a_component_changed_since_is_a_conflict(lib, dl, tmp_path):
    import_archive(fx.generic(dl), lib)
    old = lib.versions.now()["symbol", "MYPART"]
    import_archive(_other_version(tmp_path / "new"), lib)
    version = lib.versions.all()[-1]
    note = ki.top_symbols(parse(fx.sym("MYPART", extra_props='(property "Note" "mine")')))
    lib.write_symbols(note, "20241209", replace=["MYPART"])   # in KiCad, no version has it yet
    mine = lib.versions.now()["symbol", "MYPART"]
    res = _undo(lib, version)
    assert [i.name for p in res.plans for i in p.unresolved()] == ["MYPART"]
    _apply(lib, res, "skip")
    assert lib.versions.now()["symbol", "MYPART"] == mine

    _apply(lib, _undo(lib, version, {("symbol", "MYPART")}), "replace")
    assert lib.versions.now()["symbol", "MYPART"] == old
    assert mine in [v.tree["symbol", "MYPART"] for v in lib.versions.all() if v.tree]


def test_a_component_added_then_changed_is_not_removed(lib, dl):
    import_archive(fx.generic(dl), lib)
    version = lib.versions.all()[-1]
    lib.write_footprint(parse(fx.fp("SOT-23-3", descr="mine")), "SOT-23-3")
    res = _undo(lib, version)
    assert res.kept == ["SOT-23-3"] and res.removed.footprints == []
    assert res.removed.symbols == ["MYPART"]


def test_undo_one_item_only(lib, dl, tmp_path):
    import_archive(fx.generic(dl), lib)
    old = lib.versions.now()
    import_archive(_other_version(tmp_path / "new"), lib)
    new = lib.versions.now()
    key = ("model", "SOT-23-3.step")
    _apply(lib, _undo(lib, lib.versions.all()[-1], {key}))
    assert lib.versions.now() == {**new, key: old[key]}


def test_a_symbol_comes_with_what_it_needs(lib, dl):
    """Its parent and its footprint: KiCad refuses a library where a parent is missing."""
    import_archive(fx.generic(dl), lib)
    (child,) = ki.top_symbols(parse(fx.sym("CHILD", "MyLib:SOT-23-3")))
    child.insert(2, ["extends", QStr("MYPART")])
    lib.write_symbols([child], "20241209")
    before = lib.versions.now()
    lib.remove(Component(["CHILD", "MYPART"], ["SOT-23-3"], ["SOT-23-3.step"]))
    res = _undo(lib, lib.versions.all()[-1], {("symbol", "CHILD")})
    (plan,) = res.plans
    assert [s.name for s in plan.symbols] == ["MYPART", "CHILD"]
    _apply(lib, res)
    assert lib.versions.now() == before


def test_keep_both(lib, dl, tmp_path):
    import_archive(fx.generic(dl), lib)
    import_archive(_other_version(tmp_path / "new"), lib)
    version = lib.versions.all()[-1]
    import_archive(_other_version(tmp_path / "newer", text="third"), lib)
    _apply(lib, _undo(lib, version), "rename")
    assert lib.symbol_names() == ["MYPART", "MYPART_1"]
    path = lib.fp_dir / "SOT-23-3_1.kicad_mod"
    assert str(ki.footprint_models(parse_file(path))[0][1]) == "../libs/MyLib.3dshapes/SOT-23-3_1.step"
    symbols = {ki.symbol_name(s): s for s in ki.top_symbols(lib.load_symbols())}
    assert ki.get_property(symbols["MYPART_1"], "Footprint") == "MyLib:SOT-23-3_1"


def test_paths_of_kicad_stay(lib, dl):
    """A footprint drawn by hand, with two 3D models, one of them from KiCad."""
    lib.ensure()
    fp = parse(fx.fp("HAND", "${KICAD10_3DMODEL_DIR}/a/B.step"))
    ki.footprint_models(fp)
    fp.append(["model", QStr("../libs/MyLib.3dshapes/own.step")])
    lib.write_footprint(fp, "HAND")
    (lib.model_dir / "own.step").write_text("own")
    text = (lib.fp_dir / "HAND.kicad_mod").read_text()
    lib.remove(Component(footprints=["HAND"], models=["own.step"]))
    _apply(lib, _undo(lib, lib.versions.all()[-1]))
    assert (lib.fp_dir / "HAND.kicad_mod").read_text() == text
    assert (lib.model_dir / "own.step").read_text() == "own"


@pytest.mark.parametrize("seed", range(6))
def test_go_back_to_any_version(lib, dl, tmp_path, seed):
    """After changes made at random, in kimport and outside, every version comes back exactly."""
    rnd = random.Random(seed)
    refs = ["AAA", "BBB", "CCC"]
    archives = [fx.generic(dl, r) for r in refs] + [fx.samacsys(dl)] + [
        _other_version(tmp_path / f"new{t}", r, t) for r in refs for t in ("2", "3")]
    for step in range(12):
        what = rnd.random()
        if what < 0.55 or not lib.symbol_names():
            import_archive(rnd.choice(archives), lib)
        elif what < 0.8:
            lib.remove(lib.present(Component([rnd.choice(lib.symbol_names())],
                                             rnd.sample(lib.footprint_names(), min(
                                                 1, len(lib.footprint_names()))),
                                             ["SOT-23-3.step", "TPS62130RGTR.stp"])))
        else:
            lib.write_footprint(parse(fx.fp(f"H{step % 2}", descr=str(step))), f"H{step % 2}")
            import_archive(rnd.choice(archives), lib)
    versions = lib.versions.all()
    assert len(versions) > 6
    for v in rnd.sample(versions, len(versions)):
        _apply(lib, restore.go_back(Importer(lib), v))
        assert lib.versions.now() == v.tree
    assert len({v.number for v in lib.versions.all()}) == len(lib.versions.all())


def test_going_back_goes_through_the_review(session, tmp_path):
    lib = session.active_library()
    component = import_archive(fx.samacsys(tmp_path), lib).component
    lib.remove(component)
    import_archive(fx.generic(tmp_path), lib)
    session.reload()
    history = session.history_job()()
    assert [v.number for v in history.versions] == [1, 2, 3, 4] and history.current is None
    assert history.size > 0 and history.now == lib.versions.now()

    keys = session.restored("A", session.go_back_job(history.versions[1])())
    assert lib.symbol_names() == ["MYPART"]                   # not before "Apply"
    groups = {g.key: g for g in session.review_groups()}
    assert [groups[k].change for k in keys] == [review.ADD, review.REMOVE]
    assert [(p.kind, p.change) for p in groups[keys[1]].parts] == [
        ("symbol", review.REMOVE), ("footprint", review.REMOVE), ("model", review.REMOVE)]
    # What comes back is not standardized again.
    assert len(session.staged()) == 1 and session.to_standardize() == []
    assert session.copy_standard() == [] and session.set_value("fields", True) == []
    # Asked again: not twice in the review.
    session.restored("A", session.go_back_job(history.versions[1])())
    assert session.changes.count("A") == 2
    session.applied(session.apply_job()())
    assert lib.versions.now() == history.versions[1].tree and session.changes.count() == 0

    # Another version of the same item: the last request counts.
    session.restored("A", session.go_back_job(history.versions[0])())
    assert session.changes.marked("A", session.review_groups()[0].key)
    session.restored("A", session.go_back_job(history.versions[3])())
    session.applied(session.apply_job()())
    assert lib.versions.now() == history.versions[3].tree

    plan = session.go_back_job(history.versions[1])()
    session.settings_saved(Config())                          # deleted while the job ran
    assert session.restored("A", plan) == [] and session.changes.count() == 0
