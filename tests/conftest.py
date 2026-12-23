"""Fixtures of several test files."""

import pytest

from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    (tmp_path / "project").mkdir()
    return Library(LibraryProfile("MyLib", str(tmp_path / "libs")), tmp_path / "project")


@pytest.fixture
def dl(tmp_path):
    d = tmp_path / "downloads"
    d.mkdir()
    return d
