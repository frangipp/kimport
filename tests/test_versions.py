"""The history of a library: one version per change."""

import json
import os
import shutil
from pathlib import Path

import pytest

import fixtures as fx
from kimport.importing import review
from kimport.importing.importer import Importer, import_archive
from kimport.kicad import items as ki
from kimport.kicad.sexpr import dumps, parse
from kimport.libraries import versions as vs
from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile


def _draw(lib, name, text=""):
    """A symbol made in KiCad."""
    lib.write_symbols(ki.top_symbols(parse(fx.sym(name, extra_props=text))), "20241209",
                      replace=[name])


def _changes(version):
    return [(d.kind, d.name, "added" if d.before is None else "removed" if d.after is None
             else "changed") for d in version.changes]


def _old_kimport(lib, folder, *paths, **entry):
    """What versions of kimport without a history left: a copy of files, and a line."""
    backup = lib.meta_dir / "backups" / folder
    for p in paths:
        dst = backup / p.relative_to(lib.root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
    backup.mkdir(parents=True, exist_ok=True)
    lib.log({**entry, "backup": f"C:\\somewhere\\.kimport\\backups\\{folder}"})


def test_one_version_for_each_apply(lib, dl):
    imp = Importer(lib)
    plans = [imp.analyze(a) for a in (fx.generic(dl), fx.samacsys(dl))]
    report = review.apply_changes(imp, [review.StagedImport("MyLib", p) for p in plans], {})
    start, first = lib.versions.all()
    assert (start.kind, start.tree, start.changes) == (vs.START, {}, [])
    assert first.text == "Import of MYPART, TPS62130RGTR" and first.kind == vs.APPLY
    assert len(first.changes) == 6 and first.tree == lib.versions.now()
    assert "Version 2 of MyLib" in report.text()
    # Applied again: nothing new, so no version.
    plans = [imp.analyze(fx.generic(dl))]
    report = review.apply_changes(imp, [review.StagedImport("MyLib", p) for p in plans], {})
    assert report.version is None and len(lib.versions.all()) == 2
    review.apply_changes(imp, [], {"x": report.results[0].component})
    assert lib.versions.all()[-1].text == "Removal of MYPART"


def test_what_was_done_outside_kimport_has_its_own_version(lib, dl):
    import_archive(fx.generic(dl), lib)
    assert lib.versions.current() is None
    _draw(lib, "HAND")
    _draw(lib, "MYPART", '(property "Note" "checked" (at 0 0 0))')
    (lib.model_dir / "SOT-23-3.step").unlink()
    seen = [("symbol", "HAND", "added"), ("symbol", "MYPART", "changed"),
            ("model", "SOT-23-3.step", "removed")]
    assert _changes(lib.versions.current()) == seen
    assert len(lib.versions.all()) == 2                       # only looked at
    import_archive(fx.samacsys(dl), lib)
    outside, last = lib.versions.all()[-2:]
    assert (outside.kind, _changes(outside)) == (vs.OUTSIDE, seen)
    assert last.text == "Import of TPS62130RGTR" and len(last.changes) == 3


def test_a_file_changed_at_once_is_seen(lib, dl):
    """Same size, same date: only its content tells."""
    import_archive(fx.generic(dl), lib)
    path = lib.model_dir / "SOT-23-3.step"
    stat, data = path.stat(), path.read_bytes()
    path.write_bytes(data[:-1] + b"!")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert _changes(lib.versions.current()) == [("model", "SOT-23-3.step", "changed")]


def test_sizes(lib, dl):
    import_archive(fx.generic(dl), lib)
    other = Library(LibraryProfile("Other", str(lib.root)), lib.project_dir)   # same folder
    import_archive(fx.samacsys(dl), other)
    s = lib.sizes()
    assert s.models == (lib.model_dir / "SOT-23-3.step").stat().st_size
    assert s.files == s.models + s.footprints + s.symbols
    everything = sum(p.stat().st_size for p in lib.versions.objects.glob("*/*"))
    assert 0 < s.history < everything and s.leftovers == 0
    other.delete_files()
    assert lib.sizes().leftovers > 0 and lib.sizes().files == s.files


def test_the_same_content_is_kept_once(lib, dl, tmp_path):
    import_archive(fx.generic(dl), lib)
    files = len(list(lib.versions.objects.glob("*/*")))
    assert files == 3 and lib.versions.size() > 0
    (lib.model_dir / "copy.step").write_bytes((lib.model_dir / "SOT-23-3.step").read_bytes())
    import_archive(fx.samacsys(dl), lib)
    assert len(list(lib.versions.objects.glob("*/*"))) == files + 3


def test_the_history_follows_a_library(lib, dl, tmp_path):
    """Another name, another layout, another folder, another project: nothing has changed."""
    import_archive(fx.generic(dl), lib)
    kept = [(v.number, v.tree) for v in lib.versions.all()]
    new = lib
    for name, root, project, layout in (
            ("Parts", lib.root, lib.project_dir, {}),
            ("Parts", lib.root, lib.project_dir, {"models": "3d", "footprints": "fp/{name}.pretty"}),
            ("Parts", tmp_path / "far" / "away", lib.project_dir, {}),
            ("Other", tmp_path / "far" / "away", tmp_path / "far", {})):
        old, new = new, Library(LibraryProfile(name, str(root), **layout), project)
        old.relocate(new)
        assert [(v.number, v.tree) for v in new.versions.all()] == kept
        assert new.versions.current() is None
        assert not old.versions.exist() or old.versions.file == new.versions.file
    (link,) = [x for (kind, _), x in new.versions.now().items() if kind == "symbol"]
    assert ki.get_property(new.versions.node("symbol", link), "Footprint") == "Other:SOT-23-3"


def test_old_versions_can_be_deleted(lib, dl):
    other = Library(LibraryProfile("Other", str(lib.root)), lib.project_dir)   # same folder
    import_archive(fx.ultralibrarian(dl), other)
    import_archive(fx.generic(dl), lib)
    lib.remove(lib.present(review.Component(symbols=["MYPART"], footprints=["SOT-23-3"],
                                            models=["SOT-23-3.step"])))
    import_archive(fx.samacsys(dl), lib)
    size, all_, last = lib.versions.size(), other.versions.all(), lib.versions.all()[-1]
    with pytest.raises(ValueError):
        lib.versions.forget_before(99)
    lib.versions.forget_before(last.number)
    (only,) = lib.versions.all()
    assert (only.number, only.text, only.tree, only.changes) == (4, last.text, last.tree, [])
    assert lib.versions.size() < size
    for v in (only, *all_):
        for content in v.tree.values():
            lib.versions.read(content)                        # everything needed is still there
    import_archive(fx.generic(dl), lib)
    assert [v.number for v in lib.versions.all()] == [4, 5]


def test_damaged_history(lib, dl):
    import_archive(fx.generic(dl), lib)
    with open(lib.versions.file, "a") as f:
        f.write('{"version": 3, "date"')                      # the power went off
    lib.versions.index_file.write_text("{")
    import_archive(fx.samacsys(dl), lib)
    assert [v.number for v in lib.versions.all()] == [1, 2, 3]
    assert lib.versions.all()[-1].tree == lib.versions.now()
    content = lib.versions.now()["symbol", "MYPART"]
    lib.versions._object(content).write_bytes(b"?")
    with pytest.raises(ValueError):
        lib.versions.read(content)


def test_the_backups_of_the_former_versions_begin_the_history(lib, dl):
    """An import, one that replaces everything, then a removal, as kimport 0.10 kept them."""
    component = import_archive(fx.generic(dl), lib).component
    states = [lib.versions.all()[-1].tree]
    shutil.rmtree(lib.meta_dir)
    fp, model = lib.fp_dir / "SOT-23-3.kicad_mod", lib.model_dir / "SOT-23-3.step"
    empty = lib.sym_file.read_text()
    lib.sym_file.write_text(dumps(ki.new_symbol_lib()))
    _old_kimport(lib, "20260101-100000-000000", lib.sym_file, action="import",
                 reference="MYPART", written=["3D model SOT-23-3.step", "footprint MyLib:SOT-23-3",
                                              "symbol MyLib:MYPART -> MyLib:SOT-23-3"])
    lib.sym_file.write_text(empty)
    fp.write_text(fp.read_text().replace("../libs", "../elsewhere"))      # another project then
    _old_kimport(lib, "20260102-100000-000000", lib.sym_file, fp, model, action="import",
                 reference="NEW", written=["footprint MyLib:SOT-23-3"])
    _draw(lib, "MYPART", '(property "Note" "new" (at 0 0 0))')
    model.write_text("new")
    lib.relink_models()
    shutil.rmtree(lib.meta_dir / "backups" / max(
        p.name for p in (lib.meta_dir / "backups").iterdir()))        # made by relink_models
    states.append(lib.versions.now())
    _old_kimport(lib, "20260103-100000-000000", lib.sym_file, fp, model, action="remove",
                 items=component.to_dict())
    (lib.meta_dir / "backups" / "mine").mkdir()
    (lib.meta_dir / "backups" / "20260104-000000-000000").mkdir()         # another library
    lib.sym_file.write_text(dumps(ki.new_symbol_lib()))
    fp.unlink()
    model.unlink()

    found = lib.versions.start()
    assert [(v.number, v.date[:10], v.text) for v in found] == [
        (1, "2026-01-01", vs.START_TEXT), (2, "2026-01-01", "Import of MYPART"),
        (3, "2026-01-02", "Import of NEW"), (4, "2026-01-03", "Removal of MYPART")]
    assert [v.tree for v in found] == [{}, *states, {}]
    assert [v.tree for v in lib.versions.all()] == [v.tree for v in found]


def test_one_line_per_version(lib, dl):
    import_archive(fx.generic(dl), lib)
    first, second = map(json.loads, Path(lib.versions.file).read_text().splitlines())
    assert first["new"] == {} and sorted(second["new"]) == ["footprint", "model", "symbol"]
