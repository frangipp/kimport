"""Fixtures of several test files."""

import pytest

from kimport.app.config import Config
from kimport.app.session import Session
from kimport.kicad.kicadcli import KicadCli
from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    (tmp_path / "project").mkdir()
    return Library(LibraryProfile("MyLib", str(tmp_path / "libs")), tmp_path / "project")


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


@pytest.fixture
def dl(tmp_path):
    d = tmp_path / "downloads"
    d.mkdir()
    return d
