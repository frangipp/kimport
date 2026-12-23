"""Fixtures of several test files."""

import webbrowser

import pytest

from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile
from kimport.search import web
from kimport.search.found import SearchError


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


@pytest.fixture(autouse=True)
def no_internet(monkeypatch):
    """No test goes on the internet, nor opens a browser."""
    def refused(*args, **kwargs):
        raise SearchError("no internet in the tests")

    monkeypatch.setattr(web, "fetch", refused)
    monkeypatch.setattr(webbrowser, "open", refused)
