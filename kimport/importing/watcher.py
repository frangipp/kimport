"""Watches folders (e.g. Downloads) for new archives.

It works by polling (no external dependency): a file is only reported once its
size is stable, so that a download in progress is never read.
"""

from __future__ import annotations

import fnmatch
import time
from pathlib import Path
from typing import Dict, Iterable, List, Tuple


class DownloadWatcher:
    def __init__(self, dirs: Iterable[Path], pattern: str = "*.zip", settle_s: float = 2.0):
        self.dirs = [Path(d) for d in dirs]
        self.pattern = pattern
        self.settle_s = settle_s
        self._known: Dict[Path, Tuple[int, float]] = {}
        self._pending: Dict[Path, Tuple[int, float]] = {}
        for p in self._scan():  # files already there are ignored
            self._known[p] = self._stat(p)

    def _scan(self) -> List[Path]:
        out = []
        for d in self.dirs:
            if d.is_dir():
                out += [p for p in d.iterdir()
                        if p.is_file() and fnmatch.fnmatch(p.name.lower(), self.pattern.lower())]
        return out

    @staticmethod
    def _stat(p: Path) -> Tuple[int, float]:
        st = p.stat()
        return st.st_size, st.st_mtime

    def poll(self) -> List[Path]:
        """Return the new, complete archives since the last call."""
        now = time.monotonic()
        ready = []
        for p in self._scan():
            try:
                st = self._stat(p)
            except OSError:
                continue
            if self._known.get(p) == st:
                continue
            prev = self._pending.get(p)
            if prev is None or prev[0] != st[0]:
                self._pending[p] = (st[0], now)
            elif now - prev[1] >= self.settle_s:
                ready.append(p)
                self._known[p] = st
                del self._pending[p]
        return ready
