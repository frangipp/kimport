"""Controls of the window and its background worker, each one alone."""

import threading
import time

import pytest

wx = pytest.importorskip("wx")

from window.controls.cover import Cover  # noqa: E402
from window.controls.theme import Dark  # noqa: E402
from window.controls.widgets import DropDown, line_colour  # noqa: E402
from window.worker import Worker  # noqa: E402


def test_log_line_colours():
    assert line_colour("  + footprint A:B") == Dark.OK
    assert line_colour("  ! 3D model x is not linked") == Dark.WARN
    assert line_colour("✗ x.zip: unreadable archive") == Dark.ERROR
    assert line_colour("  = symbol A (already present, identical)") == Dark.MUTED
    assert line_colour("Reference  : X") == Dark.FG


def test_worker_runs_jobs_in_order():
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    w, out = Worker(), []
    for i in range(5):
        w.submit(lambda i=i: i * 2, lambda ok, r: out.append((ok, r)))
    w.submit(lambda: 1 / 0, lambda ok, r: out.append((ok, type(r).__name__)))
    t = time.time()
    while len(out) < 6 and time.time() - t < 5:
        wx.GetApp().ProcessPendingEvents()
        wx.Yield()
        time.sleep(0.01)
    assert out == [(True, 0), (True, 2), (True, 4), (True, 6), (True, 8),
                   (False, "ZeroDivisionError")]


def test_worker_shutdown_finishes_current_job_and_drops_queue():
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    started, ran = threading.Event(), []

    def slow():
        started.set()
        time.sleep(0.3)
        ran.append("slow")

    w = Worker()
    w.submit(slow, lambda ok, r: None)
    for i in range(3):
        w.submit(lambda i=i: ran.append(i), lambda ok, r: None)
    assert started.wait(5) and w.pending == 4
    assert w.shutdown(timeout=5)       # waits for the current task...
    assert ran == ["slow"]             # ...and drops the pending ones
    assert w.pending == 0 and not w.busy
    w.submit(lambda: ran.append("late"), lambda ok, r: None)  # ignored after the shutdown
    time.sleep(0.05)
    assert ran == ["slow"]


def test_dropdown_behaves_like_choice():
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    frame = wx.Frame(None)
    dd, got = DropDown(frame, ["A", "B", "C"]), []
    dd.Bind(wx.EVT_CHOICE, lambda e: got.append((e.GetSelection(), e.GetString())))
    assert dd.GetSelection() == wx.NOT_FOUND and dd.GetStringSelection() == ""
    assert dd.SetStringSelection("B") and dd.GetLabel() == "B" + DropDown.ARROW
    dd._pick(2)
    dd._pick(2)  # same choice: no event
    assert got == [(2, "C")]
    dd.SetString(2, "Z")
    assert dd.GetStringSelection() == "Z"
    dd.Delete(0)
    assert dd.GetStrings() == ["B", "Z"] and dd.GetStringSelection() == "Z"
    frame.Destroy()


@pytest.mark.skipif(wx.Platform != "__WXGTK__", reason="the bug was in wx.ScreenDC on Linux")
def test_what_is_behind_a_panel_is_the_page_as_it_is_now():
    """The second panel opened showed the page that was behind the first one."""
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    frame = wx.Frame(None, size=(200, 200))
    page = wx.Panel(frame)
    cover = Cover(frame, lambda: None)
    frame.Show()
    try:
        for colour, channel in ((wx.Colour(200, 0, 0), 0), (wx.Colour(0, 200, 0), 1)):
            page.SetBackgroundColour(colour)
            page.Refresh()
            end = time.time() + 0.3
            while time.time() < end:
                wx.Yield()
                time.sleep(0.01)
            cover.take(page)
            seen = cover.picture.ConvertToImage().GetData()[:3]
            assert seen[channel] > 50 and sum(seen) == seen[channel]
    finally:
        frame.Destroy()
