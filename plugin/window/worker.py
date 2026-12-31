"""Runs long tasks (analysis, import, copy, removal) outside the UI, one at a
time and in order: writes to a library never overlap, and the window stays
responsive. Tasks that only read may use several threads.

On closing, ``shutdown`` drops the pending tasks and lets the current one finish:
a write is never cut in half.

Each task may have a label ("Searching EasyEDA…"): ``activity`` lists those of the tasks not
finished yet, for the animated sign of the window.

``Collector`` keeps the garbage collector of Python out of these threads."""

from __future__ import annotations

import gc
import queue
import threading
import time
import itertools
from typing import Any, Callable, Dict, List

import wx

_STOP = object()
COLLECT_EVERY = 500                      # milliseconds


class Worker:
    def __init__(self, threads: int = 1, on_change: Callable[[], None] = lambda: None):
        """``on_change``: called in the UI thread each time a task is added or has ended."""
        self.on_change = on_change
        self._jobs: "queue.Queue" = queue.Queue()
        self._pending = 0
        self._labels: Dict[int, str] = {}      # task -> label, until its result is delivered
        self._ids = itertools.count()
        self._lock = threading.Lock()
        self.alive = True
        self._threads = [threading.Thread(target=self._run, name="kimport-worker", daemon=True)
                         for _ in range(threads)]
        for t in self._threads:
            t.start()

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._pending > 0

    @property
    def pending(self) -> int:
        """Tasks whose result was not delivered yet."""
        with self._lock:
            return self._pending

    def activity(self) -> List[str]:
        """Labels of the tasks running or queued, oldest first."""
        with self._lock:
            return [label for _, label in sorted(self._labels.items()) if label]

    def submit(self, job: Callable[[], Any], done: Callable[[bool, Any], None],
               label: str = "") -> None:
        """Run ``job()`` in the background, then ``done(ok, result or exception)`` in
        the UI thread. ``label``: what the task does, shown while it runs."""
        with self._lock:
            if not self.alive:
                return
            self._pending += 1
            task = next(self._ids)
            self._labels[task] = label
        self._jobs.put((task, job, done))
        self.on_change()

    def cancel_pending(self) -> int:
        """Drop the tasks not started yet; returns how many."""
        dropped = 0
        while True:
            try:
                item = self._jobs.get_nowait()
            except queue.Empty:
                break
            if item is not _STOP:
                dropped += 1
                with self._lock:
                    self._labels.pop(item[0], None)
        with self._lock:
            self._pending -= dropped
        return dropped

    def shutdown(self, timeout: float = 60.0) -> bool:
        """Drop the pending tasks, wait for the current one to finish (at most
        ``timeout`` seconds) and stop the thread. Nothing more is delivered to the
        UI. Returns True if the thread ended properly."""
        with self._lock:
            self.alive = False
        self.cancel_pending()
        for _ in self._threads:
            self._jobs.put(_STOP)
        end = time.monotonic() + timeout
        for t in self._threads:
            t.join(max(0.0, end - time.monotonic()))
        with self._lock:
            self._pending = 0
            self._labels.clear()
        return not any(t.is_alive() for t in self._threads)

    def _run(self) -> None:
        while True:
            item = self._jobs.get()
            if item is _STOP:
                return
            task, job, done = item
            try:
                ok, result = True, job()
            except Exception as e:  # noqa: BLE001 - passed on to the UI
                ok, result = False, e
            if self.alive:
                wx.CallAfter(self._deliver, task, done, ok, result)

    def _deliver(self, task, done, ok, result) -> None:
        with self._lock:
            self._pending -= 1
            self._labels.pop(task, None)
        if self.alive:
            try:
                done(ok, result)
            finally:
                self.on_change()


class Collector(wx.Timer):
    """Runs the garbage collector of Python in the UI thread, at regular times.

    Python starts it by itself in the thread that happens to need memory, often one of ours. It
    then destroys what is left of closed windows (bitmaps, OpenGL contexts), and wxWidgets
    crashes when that is done outside the UI thread."""

    def __init__(self):
        super().__init__()
        gc.disable()
        self.Start(COLLECT_EVERY)

    def Notify(self) -> None:  # noqa: N802 - wx API
        """What Python does by itself: the oldest generation that is due."""
        due = [i for i, (count, limit) in enumerate(zip(gc.get_count(), gc.get_threshold()))
               if count > limit > 0]
        if due:
            gc.collect(due[-1])

    def stop(self) -> None:
        """Only once the other threads have ended."""
        self.Stop()
        gc.enable()
