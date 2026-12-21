"""State of the window without the window: archives, pending imports, applying."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as fx  # noqa: E402
from kimport import catalog, review  # noqa: E402
from kimport.config import Config  # noqa: E402
from kimport.kicadcli import KicadCli  # noqa: E402
from kimport.profile import LibraryProfile  # noqa: E402
from kimport.session import Session  # noqa: E402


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


def _add(session, archive):
    ((row, job),) = session.add_archives([archive])
    assert row.busy
    return session.analyzed(row, *_run(job))


def _stage(session, row):
    ((row, library, job),), notes = session.prepare([row])
    assert notes == [] and session.preparing() == 1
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
