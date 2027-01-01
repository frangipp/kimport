"""Controls of the window and its background worker, each one alone."""

import gc
import threading
import time

import pytest

wx = pytest.importorskip("wx")

from window.controls.cover import Cover  # noqa: E402
from window.controls.theme import Dark  # noqa: E402
from window.controls.widgets import DropDown, line_colour  # noqa: E402
from window.worker import Collector, Worker  # noqa: E402


def test_log_line_colours():
    assert line_colour("  + footprint A:B") == Dark.OK
    assert line_colour("  ! 3D model x is not linked") == Dark.WARN
    assert line_colour("✗ x.zip: unreadable archive") == Dark.ERROR
    assert line_colour("  ✗ Symbol: the footprint has no pad for pin 2") == Dark.ALERT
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


def test_worker_tells_what_it_is_doing():
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    w, hold, started = Worker(), threading.Event(), threading.Event()
    w.submit(lambda: (started.set(), hold.wait()), lambda ok, r: None, label="Analysing a.zip…")
    assert started.wait(5)
    w.submit(lambda: None, lambda ok, r: None)                # no label: not shown
    w.submit(lambda: None, lambda ok, r: None, label="Writing…")
    assert w.activity() == ["Analysing a.zip…", "Writing…"]
    assert w.cancel_pending() == 2 and w.activity() == ["Analysing a.zip…"]
    hold.set()
    end = time.time() + 5
    while w.busy and time.time() < end:
        wx.GetApp().ProcessPendingEvents()
        time.sleep(0.01)
    assert w.activity() == []
    w.shutdown()


def test_sort_by_column():
    from window.controls.sorting import sort_key, sort_rows
    assert sorted(["R10", "r2", "R1"], key=sort_key) == ["R1", "r2", "R10"]
    assert sort_key("1.5 mm") < sort_key("10 mm")
    rows = [("B", "2"), ("a", ""), ("C10", "1"), ("C9", "3")]
    assert sort_rows(rows, lambda r: r, 0, False) == [("a", ""), ("B", "2"), ("C9", "3"),
                                                      ("C10", "1")]
    assert sort_rows(rows, lambda r: r, 0, True)[0] == ("C10", "1")
    # An empty cell goes last, whatever the order.
    assert sort_rows(rows, lambda r: r, 1, False)[-1] == ("a", "")
    assert sort_rows(rows, lambda r: r, 1, True)[-1] == ("a", "")


def test_a_click_on_a_title_sorts_then_reverses():
    from window.controls.sorting import ColumnSort
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    frame = wx.Frame(None)
    lst = wx.ListCtrl(frame, style=wx.LC_REPORT)
    for i, title in enumerate(("", "Name", "Size")):          # one column of buttons first
        lst.InsertColumn(i, title)
    redrawn = []
    sorter = ColumnSort(lst, lambda: redrawn.append(1), first=1)
    items = [("b", "10"), ("a", "9")]
    assert sorter.sort(items, lambda r: r) == items           # the order of the page

    def click(col):
        evt = wx.ListEvent(wx.wxEVT_LIST_COL_CLICK, lst.GetId())
        evt.SetColumn(col)
        lst.GetEventHandler().ProcessEvent(evt)

    click(0)                                                  # the buttons: nothing
    assert not redrawn
    click(2)
    assert sorter.sort(items, lambda r: r) == [("a", "9"), ("b", "10")] and redrawn
    click(2)
    assert sorter.sort(items, lambda r: r) == [("b", "10"), ("a", "9")]
    click(1)                                                  # another column: smallest first
    assert sorter.sort(items, lambda r: r) == [("a", "9"), ("b", "10")]
    frame.Destroy()


def test_activity_indicator_turns_while_there_is_work():
    from window.controls.activity import ActivityIndicator, describe
    app = wx.App(False) if not wx.GetApp() else wx.GetApp()  # noqa: F841
    frame = wx.Frame(None)
    tasks = []
    sign = ActivityIndicator(frame)
    size = sign.GetMinSize()
    sign.watch(lambda: list(tasks))
    assert not sign.spinner.running and sign.text.GetLabel() == ""
    tasks += ["Searching EasyEDA…", "Drawing…"]
    sign.update()
    assert sign.spinner.running and sign.text.GetLabel() == "Searching EasyEDA…  (+1)"
    assert "Drawing…" in sign.GetToolTipText()
    tasks.clear()
    sign.update()
    assert not sign.spinner.running and sign.GetMinSize() == size   # nothing moves
    assert describe(["One"]) == "One"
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


def test_garbage_is_collected_in_the_ui_thread_only():
    """A bitmap or an OpenGL context destroyed by another thread crashes kimport on Windows."""
    app = wx.GetApp() or wx.App(False)  # noqa: F841
    seen, done = [], threading.Event()

    def note(phase, _):
        seen.append(threading.current_thread() is threading.main_thread())

    def litter():
        for _ in range(20_000):                    # far more than what starts a collection
            loop = []
            loop.append(loop)
        done.set()

    gc.callbacks.append(note)
    collector = Collector()
    worker = Worker()
    try:
        worker.submit(litter, lambda ok, r: None)
        assert done.wait(10) and worker.shutdown(timeout=10)
        assert seen == []
        collector.Notify()
        assert seen and all(seen)
    finally:
        gc.callbacks.remove(note)
        collector.stop()
    assert gc.isenabled()
