"""State of the window without the window: archives, pending imports, applying."""

import pytest

import fixtures as fx
from kimport.app import archive_list
from kimport.app.config import Config
from kimport.app.session import Session, first_settings
from kimport.importing import catalog, review
from kimport.kicad import items as ki
from kimport.kicad.sexpr import find_all, parse_file
from kimport.libraries.library import Component
from kimport.libraries.profile import LibraryProfile
from kimport.standard.rules import BUILT_IN, KIMPORT, KLC


def _run(job):
    """Like the window's worker."""
    try:
        return True, job()
    except Exception as e:  # noqa: BLE001
        return False, e


def _update(session, jobs):
    for staged, job in jobs:
        assert session.updating and session.standardized(staged, *_run(job)) == ""
    assert not session.updating


def _add(session, archive):
    ((row, job),) = session.add_archives([archive])
    assert row.busy
    return session.analyzed(row, *_run(job))


def _stage(session, row):
    ((row, library, job),), notes = session.prepare([row])
    assert notes == [] and session.preparing() == [row]
    assert session.prepared(row, library, *_run(job)) == ""


def test_from_archive_to_library(session, tmp_path):
    dropped = []
    session.on_plan_dropped = dropped.append
    row = _add(session, fx.generic(tmp_path))
    assert (row.reference, row.status) == ("MYPART", catalog.PENDING)
    _stage(session, row)
    assert row.status == catalog.STAGED and session.changes.count("A") == 1
    assert [g.origin for g in session.review_groups()] == [review.STAGED]
    assert session.prepare([row]) == ([], ["MYPART is already waiting in the review."])

    session.applied(session.apply_job()())
    (row,) = session.rows
    assert row.status == catalog.IMPORTED and row.libraries == ["A"] and len(dropped) == 1
    assert session.changes.count() == 0
    assert [g.origin for g in session.review_groups()] == [review.KIMPORT]

    # Same component into the other library, then dropped before it is applied.
    session.switch_library("B")
    _stage(session, row)
    assert row.staged == ["B"]
    session.discard("B")
    assert row.staged == [] and session.changes.count() == 0


def test_unreadable_archive(session, tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_text("not a zip")
    row = _add(session, bad)
    assert row.status == catalog.ERROR and "bad.zip" in row.detail
    assert session.prepare([row]) == ([], [])


def test_result_reaches_the_row_rebuilt_by_a_reload(session, tmp_path):
    """An apply can finish (and rebuild the rows) while an archive is being analysed."""
    archive = fx.generic(tmp_path)
    _stage(session, _add(session, archive))
    session.applied(session.apply_job()())
    ((row, job),) = session.add_archives([archive])
    session.reload()
    assert all(r is not row for r in session.rows)
    shown = session.analyzed(row, *_run(job))
    assert shown in session.rows and not shown.busy and shown.plan is not None


def test_forget_drops_the_pending_import(session, tmp_path):
    row = _add(session, fx.generic(tmp_path))
    _stage(session, row)
    session.forget([row])
    assert session.rows == [] and session.changes.count() == 0


def _reopen(session):
    """Close kimport, then open it again."""
    session.close()
    again = Session(session.cfg)
    again.reload()
    return again


def test_archives_not_imported_are_there_at_the_next_start(session, tmp_path):
    ready, staged = _add(session, fx.samacsys(tmp_path)), _add(session, fx.generic(tmp_path))
    shown = ready.row(), ready.detail
    _stage(session, staged)
    session = _reopen(session)
    first, second = session.rows
    assert (first.row(), first.detail) == shown and first.status == catalog.PENDING
    assert second.archive == staged.archive and second.status == catalog.PENDING
    assert session.checked(session.missing_job()()) == []        # nothing to analyse again

    # Imported: the history of the library remembers it, and it is there once.
    _stage(session, first)
    session.applied(session.apply_job()())
    session = _reopen(session)
    assert sorted((r.archive, r.status) for r in session.rows) == [
        (ready.archive, catalog.IMPORTED), (staged.archive, catalog.PENDING)]
    assert [r.archive for r in archive_list.load(tmp_path)] == [staged.archive]

    session.forget(session.rows)                                 # forgotten for good
    assert _reopen(session).rows == []


def test_an_archive_that_was_not_analysed_is_analysed_at_the_next_start(session, tmp_path):
    archive = fx.generic(tmp_path)
    session.add_archives([archive])                              # closed before the result
    session = _reopen(session)
    assert session.checked(session.missing_job()()) == [archive]
    assert _add(session, archive) is session.rows[0] and session.rows[0].reference == "MYPART"
    session.close()


def test_an_archive_deleted_meanwhile_says_so_until_it_is_back(session, tmp_path):
    archive = fx.generic(tmp_path)
    _add(session, archive)
    content = archive.read_bytes()
    archive.unlink()
    session = _reopen(session)
    session.checked(session.missing_job()())
    (row,) = session.rows
    assert row.status == catalog.ERROR and str(archive) in row.detail
    assert session.prepare([row]) == ([], [])
    archive.write_bytes(content)
    session = _reopen(session)
    assert session.checked(session.missing_job()()) == []
    assert session.rows[0].status == catalog.PENDING


@pytest.mark.parametrize("text", ["", "{", "{}", "null", '[1, {}, {"path": 3}, null]'])
def test_a_damaged_list_of_archives_does_not_stop_kimport(session, tmp_path, text):
    (tmp_path / archive_list.FILE_NAME).write_text(text)
    session = _reopen(session)
    assert session.rows == [] and session.missing_job() is None


def test_a_list_that_cannot_be_written_does_not_stop_kimport(session, tmp_path, monkeypatch):
    def disk_full(*args):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(archive_list, "atomic_write", disk_full)
        _add(session, fx.generic(tmp_path))
    assert len(_reopen(session).rows) == 1                       # written on closing


def test_deleted_library_loses_its_pending_changes(session, tmp_path):
    row = _add(session, fx.generic(tmp_path))
    _stage(session, row)
    cfg = Config(project_dir=session.cfg.project_dir)
    cfg.set_profile(session.cfg.profile("B"))
    session.settings_saved(cfg)
    assert session.changes.count() == 0 and session.rows[0].staged == []


def test_standardize_step(session, tmp_path):
    row = _add(session, fx.samacsys(tmp_path))
    _stage(session, row)
    (staged,) = session.staged()
    (symbol,) = staged.plan.symbols
    assert "Manufacturer_Name" not in str(symbol.node)
    with pytest.raises(ValueError):
        session.set_value("fields", False)                 # built in: copy it first
    _update(session, session.copy_standard())
    _update(session, session.set_value("keep_references", True))   # saved, applied at once
    assert "Texas Instruments" in str(symbol.node)
    cfg = Config.load()
    assert cfg.standard(cfg.profile("A"))["keep_references"]
    assert not cfg.standard(cfg.profile("B"))["keep_references"]
    _update(session, session.set_value("fields", False))
    assert "Manufacturer_Name" in str(symbol.node)
    _update(session, session.set_value("fields", True))
    fix = next(f for f in staged.plan.standard.fixes if f.rule == "fields")
    _update(session, session.set_fixes(staged, [fix], False))
    assert "Manufacturer_Name" in str(symbol.node)
    session.applied(session.apply_job()())
    assert "Manufacturer_Name" in session.libraries["A"].sym_file.read_text()


def test_conflict_with_the_standardized_item(session, tmp_path):
    archive = fx.samacsys(tmp_path)
    _stage(session, _add(session, archive))
    session.applied(session.apply_job()())
    _stage(session, _add(session, archive))               # the same again: identical
    assert not review.unresolved(session.review_groups())
    _update(session, session.copy_standard())
    _update(session, session.set_value("fields", False))   # now it differs from the library
    assert review.unresolved(session.review_groups()) == 1


def test_only_the_last_click_counts(session, tmp_path):
    _stage(session, _add(session, fx.generic(tmp_path)))
    (staged,) = session.staged()
    fix = next(f for f in staged.plan.standard.fixes if f.applied)
    ((_, first),) = session.set_fixes(staged, [fix], False)
    old = first()
    ((_, second),) = session.set_fixes(staged, [fix], True)
    revision = staged.plan.standard.revision
    session.standardized(staged, True, old)                # overtaken: not shown
    assert staged.plan.standard.revision == revision and session.updating
    session.standardized(staged, *_run(second))
    assert next(f for f in staged.plan.standard.fixes if f.key == fix.key).applied

    ((_, late),) = session.set_fixes(staged, [fix], False)
    session.unstage([staged])                              # cancelled before the result
    assert session.standardized(staged, *_run(late)) == "" and not session.updating


def test_configurations(session, tmp_path):
    _stage(session, _add(session, fx.generic(tmp_path)))
    (staged,) = session.staged()
    assert session.standard_name() == KIMPORT and not session.standard_can_change()
    _update(session, session.choose_standard(KLC))
    assert staged.plan.standard.options == BUILT_IN[KLC]
    _update(session, session.copy_standard())
    assert session.standard_name() == "My configuration" and session.standard_can_change()
    _update(session, session.set_value("silk_line", 0.15))
    assert session.standard_values() == {**BUILT_IN[KLC], "silk_line": 0.15}
    _update(session, session.copy_standard())
    assert session.standard_name() == "My configuration 2"
    assert "already" in session.rename_standard("klc STRICT") and session.rename_standard(" ")
    assert session.rename_standard("Mine") == ""

    session.switch_library("B")                            # two libraries, one configuration
    session.choose_standard("Mine")
    _update(session, session.set_value("fab_line", 0.2))   # the import of A follows
    assert staged.plan.standard.options["fab_line"] == 0.2
    _update(session, session.delete_standard())
    assert {p.standard for p in Config.load().libraries} == {KIMPORT}
    assert list(Config.load().standards) == ["My configuration"]


def test_a_renamed_component_keeps_its_links(session, tmp_path):
    """The names typed in the Standardize step, down to the files of the library."""
    _stage(session, _add(session, fx.generic(tmp_path)))
    (staged,) = session.staged()
    (symbol,), (footprint,) = staged.plan.symbols, staged.plan.footprints
    assert session.rename_item(staged, "symbol", symbol, symbol.name) == ("", [])
    for kind, item, name in (("symbol", symbol, "MY_IC"), ("footprint", footprint, "MY_FP"),
                             ("model", footprint, "MY_BODY")):
        error, jobs = session.rename_item(staged, kind, item, name)
        assert not error
        _update(session, jobs)
    assert session.rename_item(staged, "footprint", footprint, " ") == ("a name is needed", [])
    (group,) = session.review_groups()
    names = {p.name for p in group.parts}
    assert {"MY_IC", "MY_FP"} < names and any(n.startswith("MY_BODY.") for n in names)
    session.applied(session.apply_job()())
    lib = session.active_library()
    assert lib.symbol_names() == ["MY_IC"] and lib.footprint_names() == ["MY_FP"]
    assert ki.get_property(ki.top_symbols(lib.load_symbols())[0], "Footprint") == "A:MY_FP"
    (model,) = ki.footprint_models(parse_file(lib.fp_dir / "MY_FP.kicad_mod"))
    (file,) = lib.model_dir.iterdir()
    assert file.stem == "MY_BODY" and str(model[1]).endswith("/" + file.name)
    (row,) = session.rows
    assert row.status == catalog.IMPORTED          # the history has the new names


def test_a_name_that_is_free_solves_a_conflict(session, tmp_path):
    row = _add(session, fx.generic(tmp_path))
    _stage(session, row)
    session.applied(session.apply_job()())
    lib = session.active_library()
    node = parse_file(lib.fp_dir / f"{lib.footprint_names()[0]}.kicad_mod")
    find_all(node, "pad")[0][1] = "99"             # another footprint has this name
    lib.begin()
    lib.write_footprint(node, lib.footprint_names()[0])
    session.reload()
    (row,) = session.rows
    _stage(session, _add(session, fx.generic(tmp_path)))
    (staged,) = session.staged()
    session.review_groups()
    (footprint,) = staged.plan.footprints
    assert staged.plan.unresolved() == [footprint]
    _update(session, session.rename_item(staged, "footprint", footprint, "FREE")[1])
    session.review_groups()
    assert [x.name for x in staged.plan.unresolved()] == [staged.plan.symbols[0].name]
    assert footprint.conflict is None              # the symbol now has another link


def test_the_footprints_of_an_import_are_chosen(session, tmp_path):
    """Several footprints: the one of the symbol, and which of the others are imported."""
    _stage(session, _add(session, fx.three_sizes(tmp_path)))
    (staged,) = session.staged()
    plan, (symbol,) = staged.plan, staged.plan.symbols
    small, large, normal = plan.footprints
    assert plan.linked() == [normal]
    assert [plan.pad_sizes(f) for f in plan.footprints] == ["smaller pads", "larger pads", ""]
    assert session.leave_out(staged, normal, True) == []           # its symbol needs it
    _update(session, session.leave_out(staged, large, True))
    assert not any(f.item == "F-M" for f in plan.standard.fixes)   # nothing left to look at
    (group,) = session.review_groups()
    assert [(p.kind, p.name) for p in group.parts] == [
        ("symbol", "X"), ("footprint", "F"), ("footprint", "F-L"), ("model", "F.step")]
    assert "used by X" in group.parts[1].note and not group.parts[2].note

    _update(session, session.link_footprint(staged, symbol, large))    # so it is imported
    assert plan.linked() == [large] and not large.left_out
    _update(session, session.rename_item(staged, "footprint", large, "BIG")[1])
    assert plan.linked() == [large] and symbol.footprint == "BIG"
    _update(session, session.leave_out(staged, normal, True))
    report = session.apply_job()()
    session.applied(report)
    lib = session.active_library()
    assert lib.footprint_names() == ["BIG", "F-L"]
    assert ki.get_property(ki.top_symbols(lib.load_symbols())[0], "Footprint") == "A:BIG"
    assert report.text().count("3D model F.step") == 1
    (group,) = session.review_groups()                             # the same order afterwards
    assert [p.name for p in group.parts] == ["X", "BIG", "F-L", "F.step"]


def test_a_symbol_without_a_footprint_gets_one(session, tmp_path):
    _stage(session, _add(session, fx.two_variants(tmp_path)))
    (staged,) = session.staged()
    plan, (symbol,) = staged.plan, staged.plan.symbols
    (group,) = session.review_groups()
    assert "footprint to choose" in group.unlinked[0] and not group.pin_errors
    _update(session, session.link_footprint(staged, symbol, plan.footprints[1]))
    (group,) = session.review_groups()
    assert symbol.footprint == "B" and group.unlinked == []


def test_an_import_keeps_at_least_one_item(session, tmp_path):
    folder = tmp_path / "part"
    folder.mkdir()
    for name in "AB":
        (folder / f"{name}.kicad_mod").write_text(fx.fp(name))
    _stage(session, _add(session, folder))
    (staged,) = session.staged()
    first, second = staged.plan.footprints
    _update(session, session.leave_out(staged, first, True))
    assert first.left_out and session.leave_out(staged, second, True) == []
    _update(session, session.leave_out(staged, first, False))
    assert not first.left_out


def test_open_another_project(session, tmp_path):
    """Its libraries replace those of the former one, and nothing waits for them any more."""
    session.changes.removals["A"] = {"R1": Component(["R1"], [], [])}
    session.cfg.standards["Mine"] = session.standard_values()
    session.choose_standard("Mine")
    session.open_project(str(tmp_path / "other"))
    assert session.libraries == {} and session.active_name() == "" and not session.changes.count()
    assert Config.load().project_dir == str(tmp_path / "other")

    session.cfg.set_profile(LibraryProfile("C", str(tmp_path / "C"), standard="Mine"))
    assert session.rename_standard("Ours") == ""             # for every project
    session.open_project(str(tmp_path / "project"))
    assert session.standard_name() == "Ours" and session.cfg.names() == ["A", "B"]


def test_first_settings_follow_the_project_of_kicad(session, tmp_path):
    session.cfg.save()
    assert first_settings(None).names() == ["A", "B"]
    assert first_settings(tmp_path / "project").names() == ["A", "B"]
    assert first_settings(tmp_path / "other").names() == []
    assert first_settings(None).project_dir == str(tmp_path / "other")     # the last one
    assert first_settings(tmp_path / "project").names() == ["A", "B"]
