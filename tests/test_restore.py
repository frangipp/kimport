"""Bringing back components from the backups of a library."""

import zipfile

import fixtures as fx
from kimport.app.config import Config
from kimport.importing import catalog, restore, review
from kimport.importing.importer import Importer, import_archive
from kimport.kicad import items as ki
from kimport.kicad.sexpr import dumps, parse, parse_file
from kimport.libraries.library import Component, Library, same_item
from kimport.libraries.profile import LibraryProfile


def _other_version(folder, ref="MYPART"):
    """The archive of ``fixtures.generic``, with everything different."""
    folder.mkdir(exist_ok=True)
    path = folder / f"{ref}.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{ref}.kicad_sym", fx.sym(ref, "X:SOT-23-3").replace("IN", "VIN"))
        z.writestr("SOT-23-3.kicad_mod", fx.fp("SOT-23-3", descr="other"))
        z.writestr("SOT-23-3.step", fx.step("other"))
    return path


def _state(lib):
    """What the library holds, without its history and backups."""
    return ({n: dumps(s) for n, s in restore._symbols(lib).items()},
            {p.name: p.read_bytes() for d in (lib.fp_dir, lib.model_dir) for p in d.iterdir()})


def _restore(lib, saved, policy=None):
    imp = Importer(lib)
    plan = restore.plan_for(saved, imp)
    if policy:
        plan.resolve(policy)
    return imp.apply(plan)


def _rows(lib):
    return [(s.name, s.contents, s.replaces, s.before) for s in restore.saved_components(lib)]


def test_a_removed_component_comes_back_as_it_was(lib, dl):
    assert not restore.has_backups(lib) and _rows(lib) == []
    import_archive(fx.generic(dl), lib)
    res = import_archive(fx.samacsys(dl), lib)
    assert restore.has_backups(lib) and _rows(lib) == []      # these imports took nothing away
    before = _state(lib)
    lib.remove(res.component)
    (saved,) = restore.saved_components(lib)
    assert (saved.name, saved.contents, saved.replaces, saved.before) == (
        "TPS62130RGTR", "symbol, footprint, 3D model", False, "Removal")
    res = _restore(lib, saved)
    assert "TPS62130RGTR restored into MyLib." in res.summary()
    assert _state(lib) == before
    assert _rows(lib) == []                                   # nothing left to bring back
    assert lib.history()[-1]["action"] == "restore"
    # The history of the imports finds it again.
    entries = catalog.history_entries({"MyLib": lib})
    assert [(e.reference, e.status) for e in entries] == [
        ("MYPART", catalog.IMPORTED), ("TPS62130RGTR", catalog.IMPORTED)]


def test_what_came_after_the_change_is_never_lost(lib, dl, tmp_path):
    import_archive(fx.generic(dl), lib)
    first = _state(lib)
    import_archive(_other_version(tmp_path / "new"), lib)     # replaces everything
    import_archive(fx.samacsys(dl), lib)                      # added later
    second = _state(lib)
    (saved,) = restore.saved_components(lib)
    assert (saved.name, saved.replaces, saved.before) == ("MYPART", True, "Import of MYPART")

    plan = restore.plan_for(saved, Importer(lib))
    assert [i.name for i in plan.unresolved()] == ["MYPART", "SOT-23-3"]    # the user must choose
    assert _state(lib) == second
    _restore(lib, saved, "skip")
    assert _state(lib) == second

    _restore(lib, saved, "replace")
    symbols, files = _state(lib)
    assert symbols == {**second[0], **first[0]} and files == {**second[1], **first[1]}
    (back,) = restore.saved_components(lib)                   # and it can be undone
    assert back.before == "Restoration of MYPART"
    _restore(lib, back, "replace")
    assert _state(lib) == second


def test_each_version_is_listed_once_under_the_change_that_took_it_away(lib, dl, tmp_path):
    res = import_archive(fx.generic(dl), lib)
    import_archive(_other_version(tmp_path / "new"), lib)
    lib.begin()
    lib.write_symbols(ki.top_symbols(parse(fx.sym("HANDMADE"))), "20241209")
    lib.remove(res.component)
    assert _rows(lib) == [
        ("MYPART", "symbol, footprint, 3D model", False, "Removal"),
        ("MYPART", "symbol, footprint, 3D model", False, "Import of MYPART")]
    new, old = restore.saved_components(lib)
    _restore(lib, old)
    assert "VIN" not in lib.sym_file.read_text()
    assert _rows(lib)[0] == ("MYPART", "symbol, footprint, 3D model", True, "Removal")
    _restore(lib, new, "replace")
    assert "VIN" in lib.sym_file.read_text() and "HANDMADE" in lib.symbol_names()
    assert (lib.model_dir / "SOT-23-3.step").read_text() == fx.step("other")


def test_a_symbol_comes_with_what_it_needs(lib, dl):
    """Its parent and its footprint, even removed at another time: KiCad refuses a library
    where a parent is missing."""
    import_archive(fx.generic(dl), lib)
    child = parse(fx.sym("CHILD", "MyLib:SOT-23-3"))
    (node,) = ki.top_symbols(child)
    node.insert(2, ["extends", ki.QStr("MYPART")])
    lib.begin()
    lib.write_symbols([node], "20241209")
    lib.remove(Component(symbols=["CHILD"]))
    lib.remove(Component(symbols=["MYPART"], footprints=["SOT-23-3"], models=["SOT-23-3.step"]))
    child = next(s for s in restore.saved_components(lib) if s.name == "CHILD")
    assert child.contents == "symbol, footprint, 3D model"
    _restore(lib, child)
    assert lib.symbol_names() == ["MYPART", "CHILD"]
    assert lib.footprint_names() == ["SOT-23-3"] and (lib.model_dir / "SOT-23-3.step").exists()


def test_a_footprint_or_a_model_alone(lib, dl):
    import_archive(fx.generic(dl), lib)
    lib.write_footprint(parse(fx.fp("HAND", "${KICAD10_3DMODEL_DIR}/a/B.step")), "HAND")
    hand = (lib.fp_dir / "HAND.kicad_mod").read_bytes()
    (lib.model_dir / "alone.step").write_text("alone")
    lib.remove(Component(footprints=["HAND"], models=["alone.step"]))
    assert _rows(lib) == [("HAND", "footprint", False, "Removal"),
                          ("alone.step", "3D model", False, "Removal")]
    for saved in restore.saved_components(lib):
        _restore(lib, saved)
    assert (lib.fp_dir / "HAND.kicad_mod").read_bytes() == hand    # path of KiCad kept
    assert (lib.model_dir / "alone.step").read_text() == "alone"


def test_paths_follow_the_project_and_the_name_of_the_library(lib, dl, tmp_path):
    res = import_archive(fx.generic(dl), lib)
    lib.remove(res.component)
    (tmp_path / "far" / "project").mkdir(parents=True)
    moved = Library(lib.profile, tmp_path / "far" / "project")
    (saved,) = restore.saved_components(moved)
    _restore(moved, saved)
    path = moved.fp_dir / "SOT-23-3.kicad_mod"
    assert str(ki.footprint_models(parse_file(path))[0][1]) == "../../libs/MyLib3D/SOT-23-3.step"
    # Files written again for another project or another name took nothing away.
    assert lib.relink_models() == 1 and _rows(lib) == []
    new = Library(LibraryProfile("Parts", str(lib.root)), lib.project_dir)
    lib.relocate(new)
    assert restore.has_backups(new) and _rows(new) == []


def test_only_the_backups_of_this_library(lib, dl):
    """Two libraries in one folder share their backups."""
    other = Library(LibraryProfile("Other", str(lib.root)), lib.project_dir)
    other.remove(import_archive(fx.generic(dl), other).component)
    assert not restore.has_backups(lib) and _rows(lib) == []
    backups = lib.meta_dir / "backups"
    (backups / "my copy").mkdir()
    (backups / "my copy" / "MyLib.kicad_sym").write_text("mine")
    (backups / "20260101-000000-000000").mkdir()
    (backups / "20260101-000000-000000" / "Other.kicad_sym").write_text("damaged")
    assert not restore.has_backups(lib)
    assert [r[0] for r in _rows(other)] == ["MYPART"]


def test_restoring_goes_through_the_review(session, tmp_path):
    lib = session.active_library()
    assert not session.has_backups()
    res = import_archive(fx.samacsys(tmp_path), lib)
    before = restore._symbols(lib)
    lib.remove(res.component)
    session.reload()
    assert session.has_backups()
    (saved,) = session.saved_job()()
    (staged,) = session.restored("A", session.restore_job([saved])())
    assert session.is_restoring(saved) and session.changes.count("A") == 1
    assert lib.symbol_names() == []                           # not before "Apply"
    (group,) = [g for g in session.review_groups() if g.origin == review.STAGED]
    assert [(p.kind, p.change) for p in group.parts] == [
        ("symbol", review.ADD), ("footprint", review.ADD), ("model", review.ADD)]
    # It comes back as it was: the rules of the library do not change it.
    assert session.staged() == [staged] and session.to_standardize() == []
    assert session.copy_standard() == [] and session.set_value("fields", True) == []
    session.applied(session.apply_job()())
    assert same_item(restore._symbols(lib)["TPS62130RGTR"], before["TPS62130RGTR"])
    assert session.changes.count() == 0 and session.saved_job()() == []

    session.settings_saved(Config())                          # deleted while the job ran
    assert session.restored("A", [staged.plan]) == []


def test_model_alone_in_the_review(session, tmp_path):
    lib = session.active_library()
    lib.ensure()
    (lib.model_dir / "alone.step").write_text("alone")
    lib.remove(Component(models=["alone.step"]))
    session.restored("A", session.restore_job(session.saved_job()())())
    (group,) = session.review_groups()
    assert [(p.kind, p.name, p.change) for p in group.parts] == [
        ("model", "alone.step", review.ADD)]
