"""The real window, never shown on screen: from an empty configuration to an applied import."""

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "plugin"), str(ROOT / "tests")]

wx = pytest.importorskip("wx")

import fixtures as fx  # noqa: E402
import main_window as mw  # noqa: E402
from kimport import catalog  # noqa: E402
from kimport.config import Config  # noqa: E402
from kimport.kicadcli import KicadCli  # noqa: E402
from kimport.session import Session  # noqa: E402


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    monkeypatch.setenv("KIMPORT_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.delenv("KICAD_API_SOCKET", raising=False)
    monkeypatch.setattr(Session, "kicad_cli", lambda self: KicadCli(None))
    shown = []
    monkeypatch.setattr(wx, "MessageBox", lambda text, *a, **k: shown.append(text))
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "p.kicad_pro").write_text("{}")
    app = wx.GetApp() or wx.App(False)
    frame = mw.MainFrame()
    frame.messages = shown
    yield frame
    frame.Close(force=True)
    app.ProcessPendingEvents()


def _wait(frame):
    end = time.time() + 10
    while frame.busy and time.time() < end:
        time.sleep(0.01)
        wx.GetApp().ProcessPendingEvents()           # delivers the results
    assert not frame.busy


def test_first_start_to_applied_import(window, tmp_path):
    page = window.libraries_page
    assert window.page == mw.LIBRARIES
    window.go(mw.REVIEW)                                  # refused: nothing configured
    assert window.page == mw.LIBRARIES and "Configure a library" in window.messages[-1]

    page.project.SetPath(str(tmp_path / "project"))
    page.root.SetPath(str(tmp_path / "libs"))
    page.fields["name"].SetValue("My Lib")
    assert page.dirty and page.save() and not page.dirty
    assert Config.load().names() == ["My_Lib"]
    assert window.lib_choice.GetStringSelection() == "My_Lib"

    window.go(mw.IMPORT)
    window.add_archives([fx.generic(tmp_path)])
    _wait(window)
    (row,) = window.session.rows
    assert row.status == catalog.PENDING and window.import_page.selected() == [row]
    assert window.steps.badges[mw.IMPORT] == "1"

    window.import_page.on_import(None)
    assert window.page == mw.STANDARDIZE and window.steps.badges[mw.STANDARDIZE] == "1"
    assert window.standardize_page.list.GetItemText(0, 1) == "preparing…"
    window.go(mw.LIBRARIES)                               # the user goes on meanwhile
    _wait(window)
    assert window.steps.badges[mw.REVIEW] == "1" and window.steps.badges[mw.STANDARDIZE] == ""
    window.go(mw.STANDARDIZE)
    (staged,) = window.standardize_page.staged
    fix = staged.plan.standard.fixes[0]
    window.set_fix(staged, fix, not fix.applied)          # computed in the background
    window.go(mw.REVIEW)
    assert window.busy and not window.review_page.apply_btn.IsEnabled()
    window.apply_changes()                                # refused: not up to date yet
    _wait(window)
    assert staged.plan.standard.fixes[0].applied != fix.applied
    assert window.review_page.apply_btn.IsEnabled()
    window.review_page.shown_key = window.review_page.groups[0].key
    window.review_page.refresh()                          # with the panel of the component

    window.apply_changes()
    _wait(window)
    assert window.session.active_library().symbol_names() == ["MYPART"]
    assert window.steps.badges[mw.REVIEW] == "" and "imported into My_Lib" in \
        window.review_page.log.GetValue()

    (group,) = window.review_page.groups                  # then remove it
    window.review_page._mark(group)
    window.refresh()
    window.apply_changes()
    _wait(window)
    assert window.session.active_library().symbol_names() == []


def test_saving_keeps_the_library_chosen_in_the_band(window, tmp_path):
    page = window.libraries_page
    page.project.SetPath(str(tmp_path / "project"))
    page.root.SetPath(str(tmp_path / "libs"))
    page.fields["name"].SetValue("One")
    page.on_new(None)
    page.fields["name"].SetValue("Two")
    assert page.save()
    window.lib_choice.SetStringSelection("One")
    window.on_switch_library(None)
    window.set_rule("arrows", False)                      # a choice made on another page
    page.favorite.SetValue(False)                         # any change
    page.on_field()
    assert page.save()
    assert Config.load().active == "One"
    assert Config.load().profile("One").standardize == {"arrows": False}
