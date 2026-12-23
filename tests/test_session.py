"""State of the window without the window: archives, pending imports, applying."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as fx  # noqa: E402
from kimport.app.config import Config  # noqa: E402
from kimport.app.session import Session  # noqa: E402
from kimport.importing import catalog, review  # noqa: E402
from kimport.kicad.kicadcli import KicadCli  # noqa: E402
from kimport.libraries.profile import LibraryProfile  # noqa: E402
from kimport.standard.rules import BUILT_IN, KIMPORT, KLC  # noqa: E402


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    monkeypatch.setenv("KIMPORT_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setattr(Session, "kicad_cli", lambda self: KicadCli(None))
    (tmp_path / "project").mkdir()
    cfg = Config(project_dir=str(tmp_path / "project"))
    for name in ("A", "B"):
        cfg.set_profile(LibraryProfile(name, str(tmp_path / name)))
    s = Session(cfg)
    s.reload()
    yield s
    s.close()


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
    _update(session, session.set_fix(staged, fix, False))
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
    ((_, first),) = session.set_fix(staged, fix, False)
    old = first()
    ((_, second),) = session.set_fix(staged, fix, True)
    revision = staged.plan.standard.revision
    session.standardized(staged, True, old)                # overtaken: not shown
    assert staged.plan.standard.revision == revision and session.updating
    session.standardized(staged, *_run(second))
    assert next(f for f in staged.plan.standard.fixes if f.key == fix.key).applied

    ((_, late),) = session.set_fix(staged, fix, False)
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
