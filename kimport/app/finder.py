"""State of the search by part number, without the window.

Like in ``session.py``, the slow work is returned as *jobs* to run in the background::

    start     -> jobs -> received     each source answers when it can
    fetch_job -> job  -> an archive, then ``Session.add_archives``
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from kimport.app.config import Config, config_path
from kimport.kicad.env import find_kicad_cli
from kimport.libraries.library import Component
from kimport.search.easyeda import EasyEda
from kimport.search.found import EASYEDA, LIBRARY, Found, rank
from kimport.search.kicad_libs import KicadLibraries
from kimport.search.own import OwnLibraries

Job = Callable[[], Any]


class Finder:
    def __init__(self, cfg: Config):
        self.text = ""                          # last search
        self.results: List[Found] = []          # the best first
        self.states: Dict[str, str] = {}        # what to show for each source
        self.waiting: List[str] = []            # sources that have not answered yet
        self._request = 0
        self.folder = config_path().parent      # archives and tools, next to the settings
        self.easyeda = EasyEda(self.folder / "tools")
        self._cli: Optional[Path] = None
        self.kicad: Optional[KicadLibraries] = None
        self.set_config(cfg)

    def set_config(self, cfg: Config) -> None:
        self.cfg = cfg
        cli = find_kicad_cli(cfg.kicad_cli)
        if self.kicad is None or cli != self._cli:      # it keeps an index: not for nothing
            self._cli, self.kicad = cli, KicadLibraries(cli)

    def _sources(self) -> list:
        out = [OwnLibraries(self.cfg.all_libraries())]
        if self.kicad.available:
            out.append(self.kicad)
        if self.cfg.online_search:
            out.append(self.easyeda)
        return out

    # ================================================================ search
    def start(self, text: str) -> List[Tuple[int, str, Job]]:
        """Jobs (request, source, job) that look for ``text``."""
        self._request += 1
        self.text, self.results = text.strip(), []
        sources = self._sources() if self.text else []
        self.waiting = [s.label for s in sources]
        self.states = {s.label: "searching…" for s in sources}
        return [(self._request, s.label, lambda s=s, text=self.text: s.search(text))
                for s in sources]

    def received(self, request: int, source: str, ok: bool, res) -> bool:
        """Returns False for the answer to an older search, which is dropped."""
        if request != self._request:
            return False
        self.waiting.remove(source)
        if ok:
            self.states[source] = f"✓ {len(res)}"
            self.results = sorted(self.results + res, key=lambda f: rank(self.text, f))
        else:
            self.states[source] = f"⚠ {res}"
        return True

    def summary(self) -> str:
        """Two lines for the log: is it finished, and the state of each source."""
        n = len(self.results)
        count = f"{n} result{'s' if n != 1 else ''}"
        first = (f"Searching for {self.text}…  {count} so far" if self.waiting
                 else f"Search finished: {count} for {self.text}")
        return first + "\n" + "    ".join(f"{name}: {state}" for name, state in
                                          self.states.items())

    # ================================================================ import
    def needs_converter(self, found: Found) -> bool:
        """A program must be downloaded first: ask the user."""
        return found.source == EASYEDA and not self.easyeda.converter.installed

    def component(self, found: Found) -> Component:
        """Items of a result that is in a library of the user."""
        return OwnLibraries(self.cfg.all_libraries()).component(found)

    def fetch_job(self, found: Found, install: bool = False) -> Job:
        """Job that returns the path of an archive holding ``found``. ``install``: the user
        agreed to download the converter."""
        if found.source == LIBRARY:
            raise ValueError("already in a library")
        source = self.easyeda if found.source == EASYEDA else self.kicad

        def job() -> Path:
            if install and self.needs_converter(found):
                self.easyeda.converter.install()
            return source.fetch(found, self.folder / "archives")

        return job

    def result(self, ident: str) -> Optional[Found]:
        return next((f for f in self.results if f.ident.lower() == ident.lower()), None)
