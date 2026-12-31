"""What the README promises about the files of the user ("Why an LLM?")."""

import os
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

import fixtures as fx
from kimport import files
from kimport.importing.archive import ArchiveError
from kimport.importing.importer import Importer, import_archive
from kimport.kicad import items as ki
from kimport.kicad.sexpr import dumps, parse, parse_file
from kimport.libraries import registration
from test_session import _add, _stage, _update

HANDMADE = fx.sym("HANDMADE", extra_props='(unknown_to_kimport "1.50" (keep yes))')


def _content(*folders):
    return {p: p.read_bytes() for d in folders for p in d.rglob("*") if p.is_file()}


@pytest.fixture
def busy(session, tmp_path):
    """A library already in use, with parts drawn by hand, then: an import that replaces a
    symbol, a footprint and a 3D model, and the removal of another component."""
    lib = session.active_library()
    for archive in (fx.generic(tmp_path), fx.samacsys(tmp_path)):
        import_archive(archive, lib)
    session.reload()
    lib.write_symbols(ki.top_symbols(parse(HANDMADE)), "20241209")
    (lib.fp_dir / "HANDMADE.kicad_mod").write_text(fx.fp("HANDMADE"))
    (tmp_path / "project" / "board.kicad_pcb").write_text("(kicad_pcb)")

    before = _content(lib.root, tmp_path / "project")
    (tmp_path / "new").mkdir()
    archive = tmp_path / "new" / "MYPART.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("MYPART.kicad_sym", fx.sym("MYPART", "X:SOT-23-3").replace("IN", "VIN"))
        z.writestr("SOT-23-3.kicad_mod", fx.fp("SOT-23-3", descr="other"))
        z.writestr("SOT-23-3.step", fx.step("other"))
    _stage(session, _add(session, archive))
    (staged,) = session.staged()
    _update(session, session.set_fixes(staged, [staged.plan.standard.fixes[0]], False))
    for item in staged.plan.items:
        item.resolution = "replace"
    old = next(g for g in session.review_groups() if g.title == "TPS62130RGTR")
    session.changes.mark(lib.name, old.key, old.component)
    session.review_groups()
    return session, lib, before


def _assert_recoverable(lib, before):
    """Every file that changed or went away is in the backups, as it was."""
    saved = [p.read_bytes() for p in (lib.meta_dir / "backups").rglob("*") if p.is_file()]
    now = _content(lib.root)
    changed = [p for p, data in before.items() if lib.root in p.parents and now.get(p) != data
               and p != lib.history_file]
    assert all(before[p] in saved for p in changed)
    return {p.name for p in changed}


def test_nothing_is_written_before_apply_then_everything_is_backed_up(busy, tmp_path):
    session, lib, before = busy
    assert _content(lib.root, tmp_path / "project") == before

    assert not session.apply_job()().errors
    assert _assert_recoverable(lib, before) == {
        "A.kicad_sym", "SOT-23-3.kicad_mod", "SOT-23-3.step",
        "QFN50P300X300X100-17N.kicad_mod", "TPS62130RGTR.step"}
    # What kimport was not asked to change is still there, as it was.
    assert _content(tmp_path / "project") == {
        p: d for p, d in before.items() if tmp_path / "project" in p.parents}
    symbols = {ki.symbol_name(s): dumps(s) for s in ki.top_symbols(lib.load_symbols())}
    assert symbols["HANDMADE"] == dumps(ki.top_symbols(parse(HANDMADE))[0])
    assert sorted(symbols) == ["HANDMADE", "MYPART"]


@pytest.mark.parametrize("name", ["A.kicad_sym", "SOT-23-3.kicad_mod"])
def test_a_write_that_fails_breaks_no_file(busy, monkeypatch, name):
    session, lib, before = busy
    session.changes.removals.clear()
    replace = os.replace

    def disk_full(src, dst):
        if Path(dst).name == name:
            raise OSError("disk full")
        replace(src, dst)

    monkeypatch.setattr(files.os, "replace", disk_full)
    (error,) = session.apply_job()().errors
    assert "disk full" in error
    path = next(p for p in before if p.name == name)
    assert path.read_bytes() == before[path]
    _assert_recoverable(lib, before)
    for p in (lib.sym_file, *lib.fp_dir.glob("*.kicad_mod")):
        parse_file(p)


# --------------------------------------------------------------- where kimport writes
RECORD = None        # list of the paths written, or None when nothing is watched


def _audit(event, args):
    if RECORD is None:
        return
    if event == "open" and isinstance(args[0], str) and args[2] & (os.O_WRONLY | os.O_RDWR):
        RECORD.append(Path(args[0]))
    elif event in ("os.rename", "os.remove", "shutil.rmtree"):
        RECORD.extend(p for p in map(Path, filter(_is_path, args[:2])) if p.is_absolute())


def _is_path(value):                         # the others are numbers of open folders
    return isinstance(value, (str, Path))


sys.addaudithook(_audit)                     # Python tells it every file that is opened


@pytest.fixture
def writes():
    """Every path that Python writes, moves or deletes during the test."""
    global RECORD
    RECORD = []
    yield RECORD
    RECORD = None


def test_kimport_writes_only_in_its_places(busy, writes, tmp_path, monkeypatch):
    session, lib, _ = busy
    temp, project = tmp_path / "temp", tmp_path / "project"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    Importer(lib).analyze(tmp_path / "MYPART.zip").cleanup()
    assert not session.apply_job()().errors
    registration.register(lib)
    session.cfg.save()
    places = {next((d.name for d in (lib.root, temp) if d in p.parents), p) for p in writes}
    tables = {project / f"{t}-lib-table{end}" for t in ("sym", "fp") for end in ("", ".kimport-tmp")}
    settings = {tmp_path / "config.json", tmp_path / "config.json.kimport-tmp"}
    assert places == {lib.root.name, "temp"} | tables | settings
    assert not list(temp.iterdir())


def test_an_unsafe_archive_writes_nothing(lib, dl, writes):
    archive = fx.zip_slip(dl)                # its file wants to go two folders up
    with pytest.raises(ArchiveError):
        Importer(lib).analyze(archive)
    assert not [p for p in writes if p.name == "evil.kicad_sym"] and not lib.root.exists()
