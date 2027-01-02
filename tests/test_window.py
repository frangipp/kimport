"""The real window, never shown on screen: from an empty configuration to an applied import."""

import hashlib
import json
import threading
import time
import webbrowser
import zipfile
from pathlib import Path

import pytest

wx = pytest.importorskip("wx")

import fixtures as fx  # noqa: E402
from kimport import __version__, checkout  # noqa: E402
from kimport.app.config import Config  # noqa: E402
from kimport.app.session import Session  # noqa: E402
from kimport.importing import catalog, pinout  # noqa: E402
from kimport.importing.importer import import_archive  # noqa: E402
from kimport.kicad import items as ki  # noqa: E402
from kimport.kicad.kicadcli import KicadCli  # noqa: E402
from kimport.kicad.sexpr import parse  # noqa: E402
from kimport.libraries.profile import LibraryProfile  # noqa: E402
from kimport.search import converter, web  # noqa: E402
from kimport.search.found import EASYEDA, Found  # noqa: E402
from kimport.search.kicad_libs import KicadLibraries  # noqa: E402
from kimport.standard.fixes import Fix  # noqa: E402
from kimport.standard.rules import RULES  # noqa: E402
import window.main_window as mw  # noqa: E402
from window.controls import drawings  # noqa: E402
from window.controls.theme import Dark  # noqa: E402
from window.controls.widgets import DropDown, ScrolledPage  # noqa: E402


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    monkeypatch.setenv("KIMPORT_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.delenv("KICAD_API_SOCKET", raising=False)
    monkeypatch.setattr(Session, "kicad_cli", lambda self: KicadCli(None))
    for box in ("MessageBox", "MessageDialog"):      # none is expected
        monkeypatch.delattr(wx, box)
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "p.kicad_pro").write_text("{}")
    app = wx.GetApp() or wx.App(False)
    frame = mw.MainFrame()
    yield frame
    frame.Close(force=True)
    app.ProcessPendingEvents()


@pytest.mark.parametrize("origin, note", [("branch x | 1a2b3c4", " - branch x | 1a2b3c4"),
                                          ("", "")])
def test_title_tells_the_branch(monkeypatch, request, origin, note):
    monkeypatch.setattr(checkout, "origin", lambda root: origin)
    frame = request.getfixturevalue("window")
    assert frame.GetTitle() == f"kimport {__version__} - Import components into KiCad{note}"


def _wait(frame):
    end = time.time() + 10
    while frame.busy and time.time() < end:
        time.sleep(0.01)
        wx.GetApp().ProcessPendingEvents()           # delivers the results
    assert not frame.busy


def _click(button):
    assert button.IsEnabled()
    button.Command(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))
    wx.GetApp().ProcessPendingEvents()


def _answer(frame, label):
    """Click a button of the banner."""
    assert frame.banner.IsShown()
    _click(next(b for b in frame.banner.buttons if b.GetLabel() == label))


def _configure(frame, tmp_path, *names):
    page = frame.libraries_page
    page.project.SetPath(str(tmp_path / "project"))
    page.root.SetPath(str(tmp_path / "libs"))
    page.fields["name"].SetValue(names[0])
    for name in names[1:]:
        page.on_new(None)
        page.fields["name"].SetValue(name)
    assert page.save()


def test_first_start_to_applied_import(window, tmp_path):
    page = window.libraries_page
    assert window.page == mw.LIBRARIES
    window.go(mw.REVIEW)                                  # refused: nothing configured
    assert window.page == mw.LIBRARIES and "Configure a library" in window.banner.text
    assert not page.next_btn.IsEnabled()

    page.project.SetPath(str(tmp_path / "project"))
    page.root.SetPath(str(tmp_path / "libs"))
    page.fields["name"].SetValue("My Lib")
    assert page.dirty and page.save_btn.IsEnabled() and not window.restart.IsShown()
    assert page.save() and not page.dirty
    assert window.restart.IsShown() and "Restart KiCad" in window.restart.text
    assert page.next_btn.IsEnabled() and not page.save_btn.IsEnabled()
    assert Config.load().names() == ["My_Lib"]
    assert window.lib_choice.GetStringSelection() == "My_Lib"

    window.go(mw.IMPORT)
    window.add_archives([fx.generic(tmp_path)])
    _wait(window)
    (row,) = window.session.rows
    assert row.status == catalog.PENDING and window.import_page.selected() == [row]
    assert window.steps.badges[mw.IMPORT] == "1"

    assert window.import_page.import_btn.IsEnabled()
    window.import_page.on_import(None)
    assert window.page == mw.STANDARDIZE and window.steps.badges[mw.STANDARDIZE] == "1"
    assert window.standardize_page.list.GetItemText(0, 1) == "preparing…"
    window.go(mw.LIBRARIES)                               # the user goes on meanwhile
    _wait(window)
    assert window.steps.badges[mw.REVIEW] == "1" and window.steps.badges[mw.STANDARDIZE] == ""
    window.go(mw.STANDARDIZE)
    (staged,) = window.standardize_page.staged
    fix = staged.plan.standard.fixes[0]
    window.set_fixes(staged, [fix], not fix.applied)          # computed in the background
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


def _history(frame):
    """Open the history of the active library."""
    _click(frame.review_page.history_btn)
    _wait(frame)
    return frame.review_page.history_panel


def _select(wxlist, *rows):
    for i in range(wxlist.GetItemCount()):
        wxlist.Select(i, i in rows)
    wx.GetApp().ProcessPendingEvents()


def _texts(wxlist):
    return [tuple(wxlist.GetItemText(i, c) for c in range(wxlist.GetColumnCount()))
            for i in range(wxlist.GetItemCount())]


def test_undo_from_the_history(window, tmp_path):
    _configure(window, tmp_path, "One", "Two")
    window.lib_choice.SetStringSelection("One")
    window.on_switch_library(None)
    lib = window.session.active_library()
    page = window.review_page
    window.go(mw.REVIEW)
    component = import_archive(fx.generic(tmp_path), lib).component
    lib.remove(component)
    window.reload()
    page.search.SetValue("something else")
    panel = _history(window)
    assert panel.IsShown() and not page.split.IsShown() and "3 versions of One" in \
        panel.hint.GetLabel()
    assert [r[0::2] for r in _texts(panel.version_list)] == [
        ("3", "Removal of MYPART"), ("2", "Import of MYPART"), ("1", "Start of the history")]
    assert _texts(panel.version_list)[0][3] == "3 removed"
    assert _texts(panel.change_list)[0] == ("MYPART", "Symbol", "removed", "as after this change")
    assert panel.undo_btn.IsEnabled() and not panel.back_btn.IsEnabled()
    window.refresh()                                      # a result of another task
    assert not page.split.IsShown()

    _select(panel.version_list, 1)                        # undone already by the removal
    assert not panel.undo_btn.IsEnabled() and panel.back_btn.IsEnabled()
    _select(panel.version_list, 2)
    assert not panel.undo_btn.IsEnabled() and not panel.forget_btn.IsEnabled()
    _select(panel.version_list, 0)
    assert panel.undo_btn.GetLabel() == "Undo this change"
    _select(panel.change_list, 2)
    assert panel.undo_btn.GetLabel() == "Undo selected items"
    _select(panel.change_list)

    _click(panel.undo_btn)
    _wait(window)
    assert lib.symbol_names() == [] and not panel.IsShown()
    assert [g.key for g in page.selected_groups()] == [page.shown_key]
    assert "are ready" in page.log.GetValue()
    window.go(mw.STANDARDIZE)                             # it comes back as it was
    assert window.standardize_page.staged == []
    window.go(mw.REVIEW)
    _history(window)
    window.lib_choice.SetStringSelection("Two")           # the panel is about "One"
    window.on_switch_library(None)
    assert not panel.IsShown()
    window.lib_choice.SetStringSelection("One")
    window.on_switch_library(None)
    _click(page.apply_btn)
    _wait(window)
    assert lib.symbol_names() == ["MYPART"]
    assert "MYPART restored into One" in page.log.GetValue()


def test_changes_outside_kimport_and_old_versions(window, tmp_path):
    _configure(window, tmp_path, "One")
    window.look = lambda: None                            # the history is opened before it looks
    lib = window.session.active_library()
    import_archive(fx.generic(tmp_path), lib)
    lib.write_footprint(parse(fx.fp("HAND")), "HAND")     # drawn in KiCad
    window.reload()
    window.go(mw.REVIEW)
    panel, page = _history(window), window.review_page
    assert _texts(panel.version_list)[0] == ("not kept yet", "", "Changes made outside kimport",
                                             "1 added")
    assert _texts(panel.change_list) == [("HAND", "Footprint", "added", "as after this change")]
    assert not panel.forget_btn.IsEnabled()
    _select(panel.version_list, 2)                        # before everything
    _click(panel.back_btn)
    _wait(window)
    _click(page.apply_btn)
    _wait(window)
    assert lib.symbol_names() == lib.footprint_names() == []

    _history(window)
    assert [r[0] for r in _texts(panel.version_list)] == ["4", "3", "2", "1"]
    _select(panel.version_list, 1)
    _click(panel.forget_btn)
    assert len(lib.versions.all()) == 4                   # it asks first
    _answer(window, "Delete them")
    _wait(window)
    assert [r[0] for r in _texts(panel.version_list)] == ["4", "3"]
    assert "deleted" in page.log.GetValue()
    _click(panel.undo_btn)
    _wait(window)
    _click(page.apply_btn)
    _wait(window)
    assert lib.symbol_names() == ["MYPART"] and lib.footprint_names() == ["HAND", "SOT-23-3"]


def _come_back(frame):
    """The user was in KiCad, and clicks on the window."""
    frame.ProcessEvent(wx.ActivateEvent(wx.wxEVT_ACTIVATE, True))
    end = time.time() + 10
    while (frame._looking or frame.busy) and time.time() < end:
        time.sleep(0.01)
        wx.GetApp().ProcessPendingEvents()
    assert not frame._looking


def test_a_footprint_deleted_outside_kimport_is_seen(window, tmp_path):
    _configure(window, tmp_path, "One")
    lib = window.session.active_library()
    window.go(mw.REVIEW)
    page = window.review_page
    import_archive(fx.generic(tmp_path), lib)
    window.reload()
    _come_back(window)
    assert not page.outside.IsShown()
    page.shown_key = page.groups[0].key
    (lib.fp_dir / "SOT-23-3.kicad_mod").unlink()          # the window stays open
    _come_back(window)
    assert [v.text for v in lib.versions.all()][2:] == ["Changes made outside kimport"]
    assert page.outside.IsShown() and "1 removed, kept as version 3" in page.outside.GetLabel()
    (group,) = page.groups
    assert [(p.kind, p.change) for p in group.parts] == [
        ("symbol", "unchanged"), ("model", "unchanged"), ("footprint", "missing")]
    assert "incomplete" in page.rows[0][1]
    assert any("can bring it back" in c.GetLabel() for c in page.inspector.GetChildren())
    _come_back(window)
    assert len(lib.versions.all()) == 3                   # nothing new

    panel = _history(window)
    assert _texts(panel.change_list) == [
        ("SOT-23-3", "Footprint", "removed", "as after this change")]
    _select(panel.version_list, 1)
    (lib.model_dir / "SOT-23-3.step").unlink()            # with the history on display
    _come_back(window)
    assert [r[0] for r in _texts(panel.version_list)] == ["4", "3", "2", "1"]
    assert panel.version.number == 2
    _select(panel.version_list, 2)
    _click(panel.back_btn)
    _wait(window)
    _click(page.apply_btn)
    _wait(window)
    _come_back(window)
    assert lib.footprint_names() == ["SOT-23-3"] and not page.outside.IsShown()
    assert [p.change for g in page.groups for p in g.parts] == ["unchanged"] * 3


def test_a_hand_made_component_removed_outside_kimport(window, tmp_path):
    _configure(window, tmp_path, "One")
    lib = window.session.active_library()
    lib.write_footprint(parse(fx.fp("HAND")), "HAND")
    window.reload()
    window.go(mw.REVIEW)
    _come_back(window)
    page = window.review_page
    (lib.fp_dir / "HAND.kicad_mod").unlink()
    _come_back(window)
    (row,) = page.rows
    assert "HAND" in row[1] and "removed outside kimport" in row[1]
    page.show_component(row[0])
    assert not page.remove_btn.IsEnabled()                # nothing left to remove
    texts = [c.GetLabel() for c in page.inspector.GetChildren()]
    assert any("can bring it back" in x for x in texts) and "Remove this component" not in texts
    _history(window)
    _click(page.history_panel.undo_btn)
    _wait(window)
    _click(page.apply_btn)
    _wait(window)
    _come_back(window)
    assert lib.footprint_names() == ["HAND"] and "removed" not in page.rows[0][1]


def test_a_change_is_kept_whatever_the_step(window, tmp_path):
    _configure(window, tmp_path, "One")
    lib = window.session.active_library()
    window.go(mw.IMPORT)
    hold = threading.Event()
    window.worker.submit(hold.wait, lambda ok, res: None)
    window.ProcessEvent(wx.ActivateEvent(wx.wxEVT_ACTIVATE, True))
    assert not window._looking                            # not while kimport works
    hold.set()
    _come_back(window)
    assert [v.text for v in lib.versions.all()] == ["Start of the history"]
    for name in ("A", "B"):
        lib.write_footprint(parse(fx.fp(name)), name)
        _come_back(window)
    assert [len(v.tree) for v in lib.versions.all()] == [0, 1, 2]
    lib.sym_file.unlink()                                 # not there: a drive that is off
    _come_back(window)
    assert len(lib.versions.all()) == 3


def test_sizes_of_the_libraries(window, tmp_path):
    _configure(window, tmp_path, "One", "Two")
    page = window.libraries_page
    lib = window.session.libraries["One"]
    import_archive(fx.generic(tmp_path), lib)
    (lib.model_dir / "SOT-23-3.step").write_bytes(b"x" * 3_000_000)
    window.go(mw.IMPORT)
    window.go(mw.LIBRARIES)
    _wait_search(window)
    page.choice._pick(1)
    page.choice._pick(0)
    assert "3D models 3.0 MB). History: " in page.size.GetValue()
    assert page.choice.notes["One"] == "3.0 MB" and "kB" in page.choice.notes["Two"]
    page.fields["name"].SetValue("New name")              # not saved yet: the same library
    page.on_field()
    page._show_size()
    assert page.choice.notes["New_name"] == "3.0 MB"
    page.on_new(None)
    assert page.size.GetValue() == ""


def test_unreadable_history(window, tmp_path):
    _configure(window, tmp_path, "One")
    lib = window.session.active_library()
    import_archive(fx.generic(tmp_path), lib)
    lib.sym_file.write_text("(kicad_symbol_lib")
    window.reload()
    window.go(mw.REVIEW)
    panel = _history(window)
    assert panel.hint.GetLabel() == "The history cannot be read."
    assert "Cannot read the history of One" in window.review_page.log.GetValue()
    assert not any(b.IsEnabled() for b in (panel.undo_btn, panel.back_btn, panel.forget_btn))
    _click(panel.close_btn)
    assert window.review_page.split.IsShown()


def test_resolve_every_conflict_at_once(window, tmp_path):
    """The 3D model of a footprint in conflict has no choice of its own: it stopped the others."""
    _configure(window, tmp_path, "One")
    lib = window.session.active_library()
    import_archive(fx.generic(tmp_path), lib)
    lib.write_symbols(ki.top_symbols(parse(fx.sym("MYPART", extra_props='(property "A" "b")'))),
                      "20241209", replace=["MYPART"])
    lib.write_footprint(parse(fx.fp("SOT-23-3", descr="other")), "SOT-23-3")
    (lib.model_dir / "SOT-23-3.step").write_text("other")
    window.reload()
    window.add_archives([fx.generic(tmp_path)])
    _wait(window)
    window.stage(window.session.rows[-1:])
    _wait(window)
    window.go(mw.REVIEW)
    page = window.review_page
    (group,) = [g for g in page.groups if g.conflicts]
    assert any(p.kind == "model" and p.item is None and p.change == "conflict"
               for p in group.parts)
    assert page.resolve_btn.IsEnabled() and not page.apply_btn.IsEnabled()
    page.resolve_all("replace")
    assert page.apply_btn.IsEnabled() and not page.resolve_btn.IsEnabled()


def test_a_pad_without_a_pin_is_shown_before_apply(window, tmp_path):
    _configure(window, tmp_path, "Lib")
    path = tmp_path / "X.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("X.kicad_sym", fx.sym("X", "L:F"))
        z.writestr("F.kicad_mod", fx.fp("F").replace('(pad "3"', '(pad "4"'))
    window.add_archives([path])
    _wait(window)
    assert "has no pad for pin 3 (OUT)" in window.session.rows[0].detail
    window.import_page.on_import(None)
    _wait(window)

    def labels(panel):
        return " ".join(" ".join(c.GetLabel().split()) for c in panel.GetChildren())

    page = window.standardize_page
    assert "the footprint has no pad for pin 3 (OUT)" in labels(page.fixes)
    assert "the symbol has no pin for pad 4" in labels(page.fixes)
    assert page.list.GetItemText(0, 1).startswith("✗ pins")
    assert page.list.GetItemTextColour(0) == Dark.ALERT
    red = [c.GetLabel() for c in page.fixes.GetChildren() if c.GetForegroundColour() == Dark.ALERT]
    assert red[0] == pinout.TITLE and len(red) == 3       # title, pin, pad
    window.go(mw.REVIEW)
    page = window.review_page
    page.shown_key = page.groups[0].key
    page.refresh()
    assert "1 pin mismatch" in labels(page)
    assert "✗ pins do not match" in page.rows[0][1] and page.rows[0][3] == Dark.ALERT
    assert "to choose" not in labels(page) + page.rows[0][1]
    assert "has no pad for pin 3 (OUT)" in labels(page.inspector)
    assert page.apply_btn.IsEnabled()                     # the user decides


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
    window.copy_standard()                                # a choice made on another page
    window.set_value("arrows", False)
    page.favorite.SetValue(False)                         # any change
    page.on_field()
    assert page.save()
    assert Config.load().active == "One"
    assert not Config.load().standard(Config.load().profile("One"))["arrows"]


def test_questions_of_the_libraries_page_are_asked_in_the_window(window, tmp_path):
    _configure(window, tmp_path, "One", "Two")
    page = window.libraries_page
    page.on_field()
    page.fields["name"].SetValue("Three")                 # leave with unsaved changes
    window.go(mw.IMPORT)
    assert window.page == mw.LIBRARIES
    _answer(window, "Stay here")
    assert window.page == mw.LIBRARIES and page.dirty and not window.banner.IsShown()
    window.go(mw.IMPORT)
    page.fields["name"].SetValue("Four")                  # the question is out of date
    assert not window.banner.IsShown()
    window.go(mw.IMPORT)
    _answer(window, "Discard them")
    assert window.page == mw.IMPORT and Config.load().names() == ["One", "Two"]

    window.go(mw.LIBRARIES)
    page.fields["symbols"].SetValue("sym/{name}.kicad_sym")
    window.go(mw.IMPORT)
    _answer(window, "Save and continue")                  # a second question: its files
    assert window.page == mw.LIBRARIES and "Move the existing files" in window.banner.text
    _answer(window, "Move the files")
    assert window.page == mw.IMPORT
    name = Config.load().names()[page.cur]
    assert (tmp_path / "libs" / "sym" / f"{name}.kicad_sym").exists()

    window.go(mw.LIBRARIES)
    _click(page.delete_btn)
    _answer(window, "Cancel")
    assert not page.dirty
    _click(page.delete_btn)
    _answer(window, "Delete the files too")
    assert (tmp_path / "libs" / "sym" / f"{name}.kicad_sym").exists()    # not before Save
    assert not page.delete_btn.IsEnabled()                # one library is needed
    _click(page.save_btn)
    assert not (tmp_path / "libs" / "sym" / f"{name}.kicad_sym").exists()


@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 2])
def test_a_message_does_not_freeze_the_window(window, scale):
    """At a Windows scaling other than 100 %, the banner laid itself out for ever."""
    banner, wrapped = window.banner, []
    banner.FromDIP = lambda value: int(value * scale)
    wrap = banner._wrap
    banner._wrap = lambda: wrapped.append(1) or (len(wrapped) < 20 and wrap())
    window.Show()
    window.ask("Delete the library?", [("Delete", None), ("Cancel", None)])
    for _ in range(5):                                    # as Windows does after each layout
        window.banner.GetParent().Layout()
        banner.GetEventHandler().ProcessEvent(wx.SizeEvent(banner.GetSize(), banner.GetId()))
        wx.GetApp().ProcessPendingEvents()
    assert len(wrapped) <= 2


def test_a_message_stays_readable_while_the_window_is_resized(window):
    window.Show()
    window.ask("Restart KiCad to see the library in its lists. " * 5, [("OK", None)])
    label, written = window.banner.label, []
    write = label.SetLabelText
    label.SetLabelText = lambda text: written.append(text) or write(text)
    height = label.GetSize().height
    for width in range(1000, 700, -10):
        window.SetSize(width, 700)
        wx.GetApp().ProcessPendingEvents()
        assert label.GetSize() == label.GetBestSize()     # whole, with its last text
        assert label.GetRect().Right < window.banner.buttons[0].GetRect().Left
    assert len(written) < 15 and label.GetSize().height >= height
    assert " ".join(label.GetLabelText().split()) == window.banner.text.strip()


def test_one_message_at_a_time(window):

    def shown():
        return [b.text[:9] for b in (window.restart, window.banner) if b.IsShown()]

    window.restart.show("⚠ Restart")
    for _ in range(2):                                    # again and again: never two of them
        window.ask("Question?", [("Yes", None), ("Cancel", None)])
        assert shown() == ["Question?"]
        window.restart.show("⚠ Restart KiCad")            # a note that comes meanwhile waits
        assert shown() == ["Question?"]
        _answer(window, "Cancel")
        assert shown() == ["⚠ Restart"]
    _click(window.restart.buttons[0])
    assert shown() == []
    window.tell("Something")                              # nothing comes back with it
    _answer(window, "OK")
    assert shown() == []


def test_typing_in_the_filter_only_changes_the_tree(window, tmp_path):
    _configure(window, tmp_path, "One")
    window.go(mw.REVIEW)
    page, emptied = window.review_page, []
    empty = page.tree.DeleteAllItems
    page.tree.DeleteAllItems = lambda: emptied.append(1) or empty()
    texts = list(page.totals.GetChildren()) + list(page.inspector.GetChildren())
    for text in ("a", "ab", "abc"):
        page.search.SetValue(text)
    assert not emptied                                    # "Nothing to show" stays there
    now = list(page.totals.GetChildren()) + list(page.inspector.GetChildren())
    assert [t.GetWindow() if isinstance(t, wx.SizerItem) else t for t in now] == \
        [t.GetWindow() if isinstance(t, wx.SizerItem) else t for t in texts]


def _scrolled_pages(parent):
    for child in parent.GetChildren():
        if isinstance(child, wx.ScrolledWindow):
            yield child
        yield from _scrolled_pages(child)


def test_a_click_does_not_move_the_page(window, tmp_path):
    """Pressing New under a question scrolled the page: the button left the mouse, and the
    click was lost."""
    _configure(window, tmp_path, "One", "Two")
    window.Show()
    page = window.libraries_page
    window.go(mw.LIBRARIES)

    def focus(control):
        """What wx sends when a control receives the keyboard. Where the page is after it."""
        event = wx.ChildFocusEvent(control)
        event.SetEventObject(control)
        page.body.GetEventHandler().ProcessEvent(event)
        return page.body.GetViewStart()[1]

    page.on_delete(None)
    wx.GetApp().Yield()
    frame, width = page.delete_btn.GetParent().GetSize().height, page.body.GetSize().width
    page.body.SetSize(width, frame + 10)                  # wx wants to show the whole frame
    assert focus(page.delete_btn) == 0
    page.body.SetSize(width, frame // 3)
    assert focus(page.kicad) > 0                          # hidden, reached with Tab: shown
    assert {type(p) for p in _scrolled_pages(window)} == {ScrolledPage}


@pytest.mark.parametrize("selected", ["nothing", "a component", "a component, by a click"])
def test_the_filter_keeps_the_keyboard(window, tmp_path, selected):
    """On Windows, emptying a tree with an active line gave the keyboard to the tree: the user
    had to click the filter again after each letter."""
    _configure(window, tmp_path, "One")
    for name in ("ALPHA", "ALPINE", "BETA"):
        archive = fx._zip(tmp_path / f"{name}.zip", {f"{name}.kicad_sym": fx.sym(name, name),
                                                     f"{name}.kicad_mod": fx.fp(name)})
        import_archive(archive, window.session.active_library())
    window.reload()
    window.Show()
    window.go(mw.REVIEW)
    page = window.review_page
    if selected != "nothing":
        page.shown_key = next(g.key for g in page.groups if g.title == "ALPHA")
        page.rows = None
        page.refresh()
        assert page.tree.GetSelections()
    if selected.endswith("click"):
        page.tree.SetFocus()
        wx.GetApp().Yield()
    page.search.SetFocus()
    wx.GetApp().Yield()
    field = wx.Window.FindFocus()
    if field is None and wx.Platform != "__WXMSW__":
        pytest.skip("no keyboard on this screen")
    assert field is not None and field is not page.tree
    for letter in "alphx":
        page.search.WriteText(letter)
        wx.GetApp().Yield()
        assert wx.Window.FindFocus() is field, f"lost after {page.search.GetValue()}"
    assert page.tree.GetCount() == 1 and page.search.GetValue() == "alphx"
    page.search.SetValue("")                              # the selection comes back with the line
    assert len(page.tree.GetSelections()) == (selected != "nothing")


def _pick(choice, text):
    """Choose an item of a drop-down list."""
    choice._pick(choice.GetStrings().index(text))


def test_layouts_of_a_library(window, tmp_path):
    """The paths show only for a custom layout."""
    _configure(window, tmp_path, "One")
    page = window.libraries_page
    path = page.fields["models"]
    assert page.layout.GetStringSelection() == "Side by side" and not path.IsShown()
    _pick(page.layout, "By type")
    assert "One.3dshapes/" in page.tree.GetValue() and not path.IsShown() and page.dirty
    _pick(page.layout, "Custom")
    assert path.IsShown() and path.GetValue() == "3dmodels/{name}.3dshapes"
    path.SetValue("3d")
    path.SetValue("3dmodels/{name}.3dshapes")             # a usual one again, by chance
    assert path.IsShown() and page.layout.GetStringSelection() == "Custom"
    path.SetValue("3d")
    _pick(page.layout, "Side by side")
    assert not page.dirty and not path.IsShown()
    _pick(page.layout, "By type")
    _click(page.save_btn)
    _answer(window, "Move the files")
    assert Config.load().library().model_dir == tmp_path / "libs" / "3dmodels" / "One.3dshapes"
    assert page.layout.GetStringSelection() == "By type"


def test_each_project_shows_its_libraries(window, tmp_path, monkeypatch):
    _configure(window, tmp_path, "One", "Two")
    page, here, other = window.libraries_page, str(tmp_path / "project"), tmp_path / "other"
    other.mkdir()
    (other / "other.kicad_pro").write_text("{}")

    page.project.text.SetValue(str(tmp_path / "oth"))     # being typed: nothing happens
    page.on_project_done()
    assert page.save() is False and "was not found" in page.log.GetValue()
    assert window.session.cfg.project_dir == here
    page.project.text.SetValue(str(other))
    page.on_project_done()
    assert window.session.cfg.project_dir == str(other) and not window.configured
    assert window.lib_choice.GetCount() == 0 and "no library in kimport yet" in page.size.GetValue()
    assert page.cfg.names() == ["MyLib"] and not page.fields["models"].IsShown()    # to fill in
    page.choose_project(here)
    assert page.cfg.names() == ["One", "Two"] and not page.dirty
    assert window.lib_choice.GetStrings() == ["One", "Two"]

    page.fields["name"].SetValue("Changed")               # not saved
    page.choose_project(str(other))
    assert "unsaved changes" in window.banner.text
    buttons = window.banner.buttons
    page.on_project_done()                                # the click on the answer leaves the field
    assert window.banner.buttons is buttons
    _answer(window, "Stay in this project")
    assert page.project.GetPath() == here and page.fields["name"].GetValue() == "Changed"
    page.choose_project(str(other))
    _answer(window, "Save and continue")
    _answer(window, "Move the files")                     # it has a new name
    assert window.session.cfg.project_dir == str(other)
    page.choose_project(here)
    assert "Changed" in page.cfg.names()

    window.add_archives([fx.generic(tmp_path)])
    _wait(window)
    window.stage(list(window.session.rows))
    _wait(window)
    window.go(mw.LIBRARIES)
    monkeypatch.setattr(mw.api, "open_project_dir", lambda *_: other)
    window.find_project()                                 # "Project open in KiCad"
    _wait_search(window)
    assert "1 change not applied yet" in window.banner.text
    _answer(window, "Open the project")
    assert not window.session.changes.count() and not window.configured


def test_window_opens_on_the_project_of_kicad(tmp_path, monkeypatch, request):
    """Even if another one was open the last time."""
    request.getfixturevalue("window")                     # sets the folders of the test
    cfg = Config(project_dir=str(tmp_path / "project"))
    cfg.set_profile(LibraryProfile("One", str(tmp_path / "libs")))
    cfg.save()
    (tmp_path / "other").mkdir()
    monkeypatch.setenv("KICAD_API_SOCKET", "ipc://none")
    monkeypatch.setattr(mw, "kicad_pid", lambda: None)
    for folder, names in ("other", []), ("project", ["One"]):
        monkeypatch.setenv("KIPRJMOD", str(tmp_path / folder))
        frame = mw.MainFrame()
        try:
            assert frame.libraries_page.project.GetPath() == str(tmp_path / folder)
            assert frame.lib_choice.GetStrings() == names
            assert frame.page == (mw.IMPORT if names else mw.LIBRARIES)
        finally:
            frame.Close(force=True)


def test_message_when_kicad_opens_another_project(window, tmp_path, monkeypatch):
    _configure(window, tmp_path, "One")
    here, other = tmp_path / "project", tmp_path / "other"
    other.mkdir()
    window.kicad_project = str(here)
    window.go(mw.IMPORT)
    monkeypatch.setenv("KICAD_API_SOCKET", "ipc://none")
    now = [None]
    monkeypatch.setattr(mw.api, "ask_project_dir", lambda *_: now[0])

    def watch(project):
        now[0] = project
        window.watch_project()
        end = time.time() + 10
        while window.project_worker.busy and time.time() < end:
            time.sleep(0.01)
            wx.GetApp().ProcessPendingEvents()

    note = window.project_note
    watch(None)                                           # a dialog is open in KiCad
    watch(here)
    assert not note.open
    watch(other)
    assert note.IsShown() and str(other) in note.text and not window.restart.IsShown()
    buttons = note.buttons
    watch(other)
    assert note.buttons is buttons                        # not drawn again each time
    window.tell("Something else")
    assert window.banner.IsShown() and not note.IsShown() and not window.restart.IsShown()
    window.drop_question()
    _click(buttons[1])                                    # "Stay here"
    watch(other)
    assert not note.open and window.configured
    assert window.restart.IsShown()                       # it waited behind

    watch(here)
    watch(other)                                          # opened again: asked again
    _click(note.buttons[0])
    assert window.session.cfg.project_dir == str(other) and not window.configured
    assert window.page == mw.LIBRARIES and not note.open
    window.libraries_page.choose_project(str(here))       # the user's choice: nothing to say
    watch(other)
    assert window.session.cfg.project_dir == str(here) and not note.open


def test_kicad_had_no_project_at_start(window, tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_API_SOCKET", "ipc://none")
    window._project_seen(True, tmp_path / "project")
    assert window.libraries_page.project.GetPath() == str(tmp_path / "project")
    assert not window.project_note.open


def test_detect_the_libraries_of_the_user(window, tmp_path, monkeypatch):
    for name, models in ("Power", "../libs/3d"), ("Logic", "../gone/3d"):
        fx.local_library(tmp_path / "libs", name, models)
    page, panel = window.libraries_page, window.libraries_page.detect
    assert "no library in kimport yet" in page.size.GetValue()              # first start
    page.project.SetPath(str(tmp_path / "project"))
    _click(page.detect_btn)
    assert page.cover.IsShown() and not page.main.IsShown()
    _wait_search(window)
    assert "No library found in the project project" in panel.hint.GetLabel()
    assert not panel.add_btn.IsEnabled() and not panel.all_box.IsEnabled()

    panel.search(tmp_path / "nowhere")
    _wait_search(window)
    assert "not found" in panel.hint.GetLabel()
    panel.search(tmp_path / "libs")
    _wait_search(window)
    assert [f.name for _, f in panel.rows] == ["Logic", "Power"]
    assert panel.add_btn.GetLabel() == "Add 2 libraries" and panel.all_box.GetValue()
    panel.rows[0][0].SetValue(False)
    panel.update_buttons()
    assert panel.add_btn.GetLabel() == "Add 1 library" and not panel.all_box.GetValue()
    panel.rows[0][0].SetValue(True)
    panel.update_buttons()
    _click(panel.add_btn)
    assert page.main.IsShown() and page.cfg.names() == ["Logic", "Power"]
    assert page.layout.GetStringSelection() == "Custom" and page.dirty
    assert not page.size.GetValue()
    assert not Config.load().libraries                    # nothing written before "Save"

    _click(page.save_btn)
    assert "1 of Logic" in window.banner.text
    _answer(window, "Leave them")
    assert Config.load().names() == ["Logic", "Power"] and not page.dirty
    assert "../gone/3d" in (tmp_path / "libs" / "Logic.pretty" / "P1.kicad_mod").read_text()

    page.open_detect()                                    # they are in kimport now
    _wait_search(window)
    assert len(panel.rows) == 2 and not any(box.IsEnabled() for box, _ in panel.rows)
    window.go(mw.IMPORT)                                  # another step closes the panel
    assert not page.cover.IsShown()


def test_buttons_follow_what_can_be_done(window, tmp_path):
    _configure(window, tmp_path, "One")
    page = window.libraries_page
    page.fields["models"].SetValue("3d")
    assert page.save_btn.IsEnabled()
    hold = threading.Event()
    window.worker.submit(hold.wait, lambda ok, res: None)
    assert not page.save_btn.IsEnabled()                  # a task is running
    hold.set()
    _wait(window)
    assert page.save_btn.IsEnabled()                      # it has ended, nothing was clicked
    page.fields["models"].SetValue("{name}.3dshapes")
    assert not page.save_btn.IsEnabled()

    window.go(mw.IMPORT)
    buttons = window.import_page.import_btn, window.import_page.forget_btn
    assert not any(b.IsEnabled() for b in buttons)
    window.add_archives([fx.generic(tmp_path)])
    _wait(window)
    assert all(b.IsEnabled() for b in buttons)
    window.import_page.on_import(None)
    _wait(window)
    window.go(mw.IMPORT)
    window.import_page.list.Select(0)
    window.import_page.update_buttons()
    assert not buttons[0].IsEnabled()                     # it already waits in the review

    window.go(mw.REVIEW)
    hold.clear()
    window.worker.submit(hold.wait, lambda ok, res: None)
    assert not window.review_page.apply_btn.IsEnabled()
    hold.set()
    _wait(window)
    assert window.review_page.apply_btn.IsEnabled()


def test_native_dark_mode_draws_the_disabled_buttons_itself(window, tmp_path):
    """A colour given once to a button would hide whether it is greyed out."""
    frame = mw.MainFrame(native_dark=True)
    try:
        _configure(frame, tmp_path, "One")
        frame.ask("?", [("Yes", None)])
        for page in range(4):
            frame.go(page)
        frame.standardize_page.open_settings()
        todo, seen = [frame], 0
        while todo:
            win = todo.pop()
            todo += win.GetChildren()
            if isinstance(win, (wx.Button, wx.CheckBox)):
                seen += 1
                assert not win.UseForegroundColour(), win.GetLabel()
        assert seen > 30
    finally:
        frame.Close(force=True)


def test_names_in_the_standardize_step(window, tmp_path):
    _configure(window, tmp_path, "One")
    fps = {f"{n}.kicad_mod": fx.fp(n) for n in ("FP", "FP-L")}
    window.add_archives([fx._zip(tmp_path / "two.zip", {"PART.kicad_sym": fx.sym("PART", "FP"),
                                                        **fps})])
    _wait(window)
    window.stage(list(window.session.rows))
    _wait(window)
    page = window.standardize_page
    (staged,) = page.staged
    assert page.names["symbol"].GetValue() == "PART" and not page.names["model"].IsEnabled()
    assert page.pickers["footprint"].IsShown() and not page.pickers["symbol"].IsShown()
    first, second = staged.plan.footprints
    page.pickers["footprint"]._pick(1)
    field = page.names["footprint"]
    assert field.GetValue() == second.name
    field.SetValue("SMALL")
    page._rename("footprint")
    _wait(window)
    assert second.name == "SMALL" == field.GetValue() and first.name != "SMALL"
    field.SetValue(first.name)                            # taken
    page._rename("footprint")
    assert field.GetValue() == "SMALL" and "already a footprint" in page.log.GetValue()


def test_a_click_on_the_3d_model_opens_the_3d_view(window, tmp_path, monkeypatch):
    if not mw.model_view.available():
        pytest.skip("no OpenGL")
    _configure(window, tmp_path, "One")
    window.add_archives([fx.generic(tmp_path)])
    _wait(window)
    window.stage(list(window.session.rows))
    _wait(window)
    page = window.standardize_page
    views = [page.views["model", original] for original in (True, False)]
    assert [v.on_click for v in views] == [None, None]     # kicad-cli is needed
    opened = []
    monkeypatch.setattr(window, "open_model", lambda plan, item, original, view:
                        opened.append((item.model.name, original)))
    window.previewer.cli = KicadCli(tmp_path / "kicad-cli")
    page.drawn = None
    page._show(changed=True)
    for view in views:
        view.open()
    assert opened == [("SOT-23-3.step", True), ("SOT-23-3.step", False)]
    assert page.views["footprint", True].on_click is None
    page.staged[0].plan.footprints[0].model = tmp_path / "x.wrl"        # KiCad would refuse
    page.drawn = None
    page._show(changed=True)
    assert [v.on_click for v in views] == [None, None]


def test_a_footprint_to_choose_is_not_an_error(window, tmp_path):
    _configure(window, tmp_path, "One")
    window.add_archives([fx.two_variants(tmp_path)])
    _wait(window)
    window.stage(list(window.session.rows))
    _wait(window)
    assert not window.standardize_page.list.GetItemText(0, 1).startswith("✗")
    window.go(mw.REVIEW)
    page = window.review_page
    assert "⚠ footprint to choose" in page.rows[0][1] and page.rows[0][3] != Dark.ALERT


def test_a_component_to_check_is_yellow_in_the_list(window, tmp_path):
    _configure(window, tmp_path, "One")
    window.add_archives([fx.generic(tmp_path)])
    _wait(window)
    window.stage(list(window.session.rows))
    _wait(window)
    page = window.standardize_page
    state = page.staged[0].plan.standard

    def colour(notes=(), **fix):
        state.notes[:], state.fixes[:] = notes, [Fix("model", "model", "F", "", **fix)]
        page.refresh()
        return page.list.GetItemTextColour(0)

    usual = colour(["F.step: well placed, 100% of the pads"])
    assert usual not in (Dark.WARN, Dark.ALERT)
    assert colour(sure=False, applied=True) == Dark.WARN
    assert colour(note="check where pin 1 is") == Dark.WARN
    assert colour(["F.wrl: position not checked (VRML model)"]) == Dark.WARN
    assert colour() == usual


def test_choice_among_several_footprints(window, tmp_path):
    _configure(window, tmp_path, "One")
    window.add_archives([fx.three_sizes(tmp_path)])
    _wait(window)
    window.stage(list(window.session.rows))
    _wait(window)
    page = window.standardize_page
    (staged,) = page.staged
    small, large, normal = staged.plan.footprints
    assert page.names["footprint"].GetValue() == "F"      # the one of the symbol, not the first

    def controls(kind):
        return [c for c in page.fixes.GetChildren() if type(c) is kind]

    (choice,) = controls(DropDown)
    boxes = [b for b in controls(wx.CheckBox) if b.GetLabel().startswith("F-")]
    assert choice.GetStringSelection() == "F"
    assert [b.GetLabel() for b in boxes] == ["F-L  (smaller pads)", "F-M  (larger pads)"]

    def click(box, on):
        box.SetValue(on)
        event = wx.CommandEvent(wx.wxEVT_CHECKBOX, box.GetId())
        event.SetInt(int(on))
        box.ProcessEvent(event)
        _wait(window)

    staged.plan.standard.notes[:] = ["F.step: not checked"] * 3
    page._toggle_others()
    assert sum("F.step: not checked" in c.GetLabel() for c in page.fixes.GetChildren()) == 1
    shared = next(b for b in controls(wx.CheckBox) if "(3 footprints)" in b.GetLabel())
    rule = next(r.id for r in RULES if r.label.lower() in shared.GetLabel())
    click(shared, False)                                  # one line for the same fix three times
    assert [f.applied for f in staged.plan.standard.fixes if f.rule == rule] == [False] * 3
    boxes = [b for b in controls(wx.CheckBox) if b.GetLabel().startswith("F-")]
    click(boxes[0], False)
    assert small.left_out and not large.left_out
    (choice,) = controls(DropDown)
    choice._pick(1)
    wx.GetApp().ProcessPendingEvents()
    _wait(window)
    assert staged.plan.linked() == [large] and page.names["footprint"].GetValue() == "F-M"
    window.go(mw.REVIEW)
    assert [p.name for p in window.review_page.groups[0].parts] == ["X", "F-M", "F", "F.step"]


def test_resolve_all_the_conflicts_with_a_3d_model(window, tmp_path):
    _configure(window, tmp_path, "Lib")
    import_archive(fx.generic(tmp_path), window.session.active_library())
    lib = window.session.active_library()
    path = lib.fp_dir / "SOT-23-3.kicad_mod"
    path.write_text(path.read_text(encoding="utf-8").replace("1.1)", "1.2)"), encoding="utf-8")
    window.session.reload()
    window.add_archives([tmp_path / "MYPART.zip"])
    _wait(window)
    window.stage(list(window.session.rows))
    _wait(window)
    window.go(mw.REVIEW)
    page = window.review_page
    assert any(p.kind == "model" for g in page.groups for p in g.parts
               if p.change == "conflict")
    page.resolve_all("replace")
    assert window.session.conflicts() == 0 and page.apply_btn.IsEnabled()


def test_settings_of_the_standard(window, tmp_path):
    _configure(window, tmp_path, "One")
    window.add_archives([fx.generic(tmp_path)])
    _wait(window)
    window.stage(list(window.session.rows))
    _wait(window)
    page = window.standardize_page
    _click(page.settings_btn)
    panel = page.settings
    assert page.cover.IsShown() and not page.main.IsShown()
    assert not panel.boxes["lines"].IsEnabled() and not panel.delete.IsEnabled()   # built in
    _click(panel.copy)
    assert panel.boxes["lines"].IsEnabled() and panel.fields["silk_line"].IsEnabled()
    panel.fields["silk_line"].SetValue("abc")
    assert "a number from" in panel.hint.GetLabel()
    panel.fields["silk_line"].SetValue("0,2")
    panel.name.SetValue("Mine")
    page.close_settings()                                 # keeps what was typed
    _wait(window)
    cfg = Config.load()
    assert cfg.profile("One").standard == "Mine"
    assert cfg.standards["Mine"]["silk_line"] == 0.2
    assert page.main.IsShown() and "Mine" in page.standard.GetLabel()
    (staged,) = page.staged
    assert staged.plan.standard.options["silk_line"] == 0.2

    page.open_settings()
    box, mark = panel.boxes["silkscreen"], panel.lists["silk_mark"]
    assert box.GetLabel() == "Silkscreen (experimental)" and not box.GetValue()
    assert mark.GetStringSelection() == "Triangle" and not mark.IsEnabled()
    window.set_value("silkscreen", True)
    assert box.GetValue() and mark.IsEnabled()
    mark._pick(1)
    assert window.session.standard_values()["silk_mark"] == "dot"
    window.set_value("lines", False)
    assert not panel.fields["silk_line"].IsEnabled()
    window.go(mw.REVIEW)                                  # leaving the page closes them
    assert not page.cover.IsShown()


@pytest.fixture
def online(window, tmp_path, monkeypatch):
    """The window with two libraries, on the Import step. EasyEDA knows one part.
    Returns what was opened in the browser."""
    wheel = fx.fake_converter()
    monkeypatch.setattr(converter, "SHA256", hashlib.sha256(wheel).hexdigest())
    monkeypatch.setattr(web, "fetch", lambda url, form=None: wheel if url == converter.URL
                        else json.dumps(fx.easyeda_answer(fx.easyeda_part())).encode())
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)
    window.session.finder.kicad = KicadLibraries(None)
    _configure(window, tmp_path, "One", "Two")
    window.go(mw.IMPORT)
    return opened


def _wait_search(window):
    end = time.time() + 20
    while (window.search_worker.busy or window.busy) and time.time() < end:
        time.sleep(0.01)
        wx.GetApp().ProcessPendingEvents()
    assert not window.search_worker.busy and not window.busy


def test_search_by_part_number(window, online):
    """From a part number to a pending import, then to a second library."""
    page, results = window.import_page, window.import_page.results

    def wait():
        _wait_search(window)

    assert not page.search_btn.IsEnabled()
    page.search.SetValue("ne555")
    _click(page.search_btn)
    wait()
    assert results.IsShown() and not page.list.IsShown() and not page.drop.IsShown()
    assert "Search finished: 1 result for ne555" in page.log.GetValue()
    assert results.list.GetItemText(0, 2) == "NE555P" and not results.import_btn.IsEnabled()

    results.list.Select(0)
    results.update_buttons()
    assert not results.sheet_btn.IsEnabled()              # EasyEDA gives no datasheet
    _click(results.import_btn)                            # asks before it downloads a program
    _answer(window, "Cancel")
    assert not window.search_worker.busy
    _click(results.import_btn)
    _answer(window, "Download and import")
    assert not results.import_btn.IsEnabled()             # not twice
    wait()
    assert window.page == mw.STANDARDIZE
    (staged,) = window.session.staged()
    assert staged.reference == "NE555P"
    window.go(mw.REVIEW)
    window.apply_changes()
    wait()
    first = window.session.active_name()
    assert window.session.active_library().symbol_names() == ["NE555P"]

    window.go(mw.IMPORT)                                  # now it is in a library
    _click(page.search_btn)
    wait()
    assert [f.origin for f in results.results] == [first, "EasyEDA: C7593"]
    results.list.Select(0)
    results.update_buttons()
    assert not results.import_btn.IsEnabled()             # already there
    window.lib_choice.SetStringSelection("One" if first == "Two" else "Two")
    window.on_switch_library(None)
    results.list.Select(0)
    _click(results.import_btn)                            # copied from the other library
    wait()
    assert window.page == mw.STANDARDIZE and len(window.session.staged()) == 1

    window.go(mw.IMPORT)
    _click(results.site_btns[0])
    wait()
    assert online == ["https://www.snapeda.com/search/?q=NE555P"]
    assert page.watch.GetValue() and window.watcher is not None
    window.set_source("easyeda", False)
    window.sources_closed()
    wait()
    assert len(results.results) == 1 and not Config.load().online_search
    page.show_archives()
    assert page.list.IsShown() and page.drop.IsShown() and not results.IsShown()


def test_buttons_of_a_result(window, online):
    page, results = window.import_page, window.import_page.results
    page.search.SetValue("NE555")
    _click(page.search_btn)
    _wait_search(window)
    icon = lambda column: results.list.GetItem(0, column).GetImage()  # noqa: E731
    assert (icon(0), icon(1)) == (drawings.ADD, drawings.OPEN)

    results.on_row_button(0, 1)
    _wait_search(window)
    assert online == ["https://www.lcsc.com/product-detail/C7593.html"]

    results.on_row_button(0, 0)
    _answer(window, "Download and add")
    assert icon(0) == drawings.ADD_OFF and results.row_tip(0, 0) == "Downloading…"
    _wait_search(window)
    assert window.page == mw.IMPORT and results.IsShown()     # the user can add others
    assert "NE555P was added to the archives" in page.log.GetValue()
    assert icon(0) == drawings.ADDED and results.row_tip(0, 0) == "Already in the archives"
    (row,) = window.session.rows
    assert row.status == catalog.PENDING
    results.on_row_button(0, 0)
    assert not window.search_worker.busy                  # already there: nothing to do

    results.list.Select(0)
    results.update_buttons()
    _click(results.import_btn)                            # with the archive already there
    assert not window.search_worker.busy
    _wait_search(window)
    assert window.page == mw.STANDARDIZE and row.status == catalog.STAGED


def test_page_of_the_sources(window, online, tmp_path, monkeypatch):
    page, panel = window.import_page, window.import_page.sources

    def tick(box, on):
        box.SetValue(on)
        event = wx.CommandEvent(wx.wxEVT_CHECKBOX, box.GetId())
        event.SetInt(on)
        box.ProcessEvent(event)

    def write(path):
        panel.new.SetValue(str(path))
        _click(panel.add_btn)
        _wait_search(window)

    page.search.SetValue("KX4812-ADJ")
    _click(page.search_btn)
    _wait_search(window)
    assert not page.results.results
    symbols = tmp_path / "KiCad" / "symbols"
    symbols.mkdir(parents=True)
    monkeypatch.setattr(window.session.finder.kicad, "symbols", symbols)
    _click(page.sources_btn)
    assert page.cover.IsShown() and not page.main.IsShown()
    if window.session.finder.kicad.available:
        assert panel.kicad_paths[0].GetValue() == str(symbols)    # can be read and copied
    tick(panel.boxes["easyeda"], False)
    assert not Config.load().online_search and not panel.add_btn.IsEnabled()

    team = str(fx.personal_libraries(tmp_path / "R&D"))
    write("R&D")
    assert "Not a full path" in panel.hint.GetLabel() and panel.new.GetValue() == "R&D"
    page.close_sources()                                  # stays open: the path is wrong
    assert page.cover.IsShown()
    write(team + "x")                                     # accepted: the drive may be off
    (line,) = panel.lines
    assert "was not found" in line.state.GetLabel() and not panel.new.GetValue()
    line.field.SetValue(team)
    assert panel.change(line) and panel.lines == [line]
    _wait_search(window)
    assert line.state.GetLabel().startswith("1 symbol file, ")
    assert Config.load().search_folders == {team: True}
    assert not page.results.results                       # searched again once, at the end
    page.close_sources()
    _wait_search(window)
    (found,) = page.results.results
    assert found.origin == "R&D: Power" and page.main.IsShown()
    page.results.on_row_button(0, 0)
    _wait_search(window)
    assert "KX4812-ADJ was added to the archives" in page.log.GetValue()

    page.open_sources()
    tick(panel.lines[0].box, False)
    window.libraries_page.save()                          # does not bring old sources back
    assert Config.load().search_folders == {team: False}
    panel.new.SetValue("not finished")
    window.go(mw.LIBRARIES)                               # another step closes the panel
    assert not page.cover.IsShown()
    window.go(mw.IMPORT)
    _wait_search(window)
    assert not page.results.results
    page.open_sources()
    assert not panel.new.GetValue()
    panel.remove(panel.lines[0])
    assert not panel.lines and not Config.load().search_folders and Path(team).is_dir()
    page.close_sources()
    _wait_search(window)


def test_the_button_under_the_mouse_is_found(window, online):
    window.Show()
    page = window.import_page
    page.search.SetValue("NE555")
    _click(page.search_btn)
    _wait_search(window)
    results = page.results.list
    wx.Yield()
    rect, x = results._row_rect(0), 3
    for button in range(2):
        assert results.button_at(wx.Point(x, rect.y + rect.height // 2)) == (0, button)
        x += results.GetColumnWidth(button)
    assert results.button_at(wx.Point(x, rect.y + rect.height // 2)) == (-1, -1)
    assert results.button_at(wx.Point(3, rect.bottom + rect.height)) == (-1, -1)


def test_no_trace_of_the_archives_on_the_results(window, online):
    """On Windows, a piece of the log stayed over the text under the results."""
    window.Show()
    page = window.import_page
    wx.Yield()
    calls = []
    for name in ("Freeze", "Layout", "Thaw", "Refresh"):
        real = getattr(page.main, name)
        setattr(page.main, name, lambda *args, n=name, f=real: calls.append(n) or f(*args))
    page._show_results(True)
    assert calls == ["Freeze", "Layout", "Thaw", "Refresh"]

    def picture():
        page.Update()
        wx.Yield()
        area = page.results.GetScreenRect()
        bitmap = wx.Bitmap(area.width, area.height)
        dc = wx.MemoryDC(bitmap)
        dc.Blit(0, 0, area.width, area.height, wx.ScreenDC(), area.x, area.y)
        dc.SelectObject(wx.NullBitmap)
        return bytes(bitmap.ConvertToImage().GetData())

    shown = picture()
    page.results.Refresh()                                # all of it drawn again
    assert picture() == shown


def test_failed_download_is_told(window, tmp_path):
    _configure(window, tmp_path, "One")
    window.go(mw.IMPORT)
    found = Found(EASYEDA, "C1", "X")
    window._fetch(found, import_it=True, install=True)
    end = time.time() + 10
    while window.search_worker.busy and time.time() < end:
        time.sleep(0.01)
        wx.GetApp().ProcessPendingEvents()
    assert "no internet" in window.import_page.log.GetValue() and not window.fetching(found)


class _Kicad:
    """What the window sees of the KiCad that launched it."""

    def __init__(self):
        self.windows, self.process = True, True

    def shown(self):
        return self.windows

    def running(self):
        return self.process


def test_kimport_hides_and_closes_with_kicad(window, monkeypatch):
    ends = []
    monkeypatch.setattr(mw.os, "_exit", ends.append)
    monkeypatch.setattr(window, "Close", lambda force: ends.append("closed"))
    window.kicad = kicad = _Kicad()
    window.Show()
    kicad.windows = False
    window.on_kicad_timer(None)                 # it never had one: this says nothing
    assert window.IsShown()
    kicad.windows = True
    window.on_kicad_timer(None)
    kicad.windows = False
    window.on_kicad_timer(None)
    assert not window.IsShown() and not ends    # at once, before the end of the process
    kicad.windows = True
    window.on_kicad_timer(None)
    assert window.IsShown()
    kicad.windows = False
    window.on_kicad_timer(None)
    window.on_kicad_timer(None)
    assert not ends
    window.kicad_gone -= mw.KICAD_GONE + 1      # a process that never ends
    window.on_kicad_timer(None)
    assert ends == ["closed"]
    kicad.windows, kicad.process = None, False  # not Windows: only the process is known
    window.on_kicad_timer(None)
    assert ends == ["closed"] * 2


def test_archives_are_still_listed_at_the_next_start(window, tmp_path):
    _configure(window, tmp_path, "One")
    ready, waiting = fx.generic(tmp_path), fx.samacsys(tmp_path)
    window.add_archives([ready])
    _wait(window)
    window.session.add_archives([waiting])               # closed before its analysis
    window.Close(force=True)
    wx.GetApp().ProcessPendingEvents()

    frame = mw.MainFrame()
    try:
        page = frame.import_page
        assert frame.page == mw.IMPORT and page.list.GetItemCount() == 2
        end = time.time() + 10
        while time.time() < end and (frame.search_worker.busy or frame.busy):
            time.sleep(0.01)
            wx.GetApp().ProcessPendingEvents()
        assert [(r.reference, r.status) for r in frame.session.rows] == [
            ("MYPART", catalog.PENDING), ("TPS62130RGTR", catalog.PENDING)]
        assert frame.steps.badges[mw.IMPORT] == "2"
        for i in range(2):
            page.list.Select(i, on=i == 0)
        _click(page.import_btn)                          # from its archive, read again
        _wait(frame)
        assert [s.reference for s in frame.session.staged()] == ["MYPART"]
    finally:
        frame.Close(force=True)


def test_work_is_shown_and_lists_can_be_sorted(window, tmp_path):
    _configure(window, tmp_path, "One")
    window.go(mw.IMPORT)
    hold = threading.Event()
    window.worker.submit(hold.wait, lambda ok, res: None, label="Writing the changes to One…")
    window.activity.update()
    assert window.activity.spinner.running
    assert window.tasks() == ["Writing the changes to One…"]
    hold.set()
    _wait(window)
    window.activity.update()
    assert not window.activity.spinner.running

    window.add_archives([fx.samacsys(tmp_path), fx.generic(tmp_path)])
    assert any(t.startswith("Analysing") for t in window.tasks())
    _wait(window)
    page = window.import_page
    names = lambda: [page.list.GetItemText(i, 0) for i in range(page.list.GetItemCount())]  # noqa: E731
    page.sorter.set(0)
    assert names() == ["LIB_TPS62130RGTR.zip", "MYPART.zip"]
    page.sorter.set(0, descending=True)
    assert names() == ["MYPART.zip", "LIB_TPS62130RGTR.zip"]
    for i in range(page.list.GetItemCount()):
        page.list.Select(i, on=i == 0)                    # the selection follows its row
    page.sorter.set(0)
    assert [r.archive for r in page.selected()] == ["MYPART.zip"]
