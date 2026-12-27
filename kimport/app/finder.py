"""State of the search by part number, without the window.

Like in ``session.py``, the slow work is returned as *jobs* to run in the background::

    start     -> jobs -> received     each source answers when it can
    fetch_job -> job  -> an archive, then ``Session.add_archives``
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple

from kimport.app.config import Config, config_path
from kimport.files import norm_path
from kimport.kicad.env import find_kicad_cli
from kimport.libraries.library import Component
from kimport.search.easyeda import EasyEda
from kimport.search.found import EASYEDA, LIBRARY, PERSONAL, Found, SearchError, rank
from kimport.search.kicad_libs import KicadLibraries
from kimport.search.own import OwnLibraries
from kimport.search.personal import PersonalLibrary, short_name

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
        self._personal: Dict[str, PersonalLibrary] = {}     # they remember what they read
        self.set_config(cfg)

    def set_config(self, cfg: Config) -> None:
        self.cfg = cfg
        cli = find_kicad_cli(cfg.kicad_cli)
        if self.kicad is None or cli != self._cli:      # it keeps an index: not for nothing
            self._cli, self.kicad = cli, KicadLibraries(cli)

    def _sources(self) -> list:
        own = self.cfg.all_libraries()
        out = [OwnLibraries(own)]
        out += self._personal_libraries(frozenset(norm_path(b.sym_file) for b in own.values()))
        if self.cfg.kicad_search and self.kicad.available:
            out.append(self.kicad)
        if self.cfg.online_search:
            out.append(self.easyeda)
        return out

    def _personal_libraries(self, own: FrozenSet[str]) -> List[PersonalLibrary]:
        """One source for each folder of the user that is switched on."""
        names = [short_name(f).lower() for f in self.cfg.search_folders]
        taken = {OwnLibraries.label.lower(), KicadLibraries.label.lower(), EasyEda.label.lower()}
        old, self._personal = self._personal, {}
        for folder in self.cfg.search_folders:
            name = short_name(folder)
            label = name if name and names.count(name.lower()) == 1 \
                and name.lower() not in taken else folder
            source = old.get(folder)
            if source is None or source.label != label:
                source = PersonalLibrary(folder, label)
            source.own = own
            source.kicad_footprints = self.kicad.footprints
            source.kicad_models = self.kicad.models
            self._personal[folder] = source
        return [self._personal[folder] for folder, on in self.cfg.search_folders.items() if on]

    def describe_job(self, path: str) -> Job:
        """Job that tells what a folder of the user holds, or why it cannot be searched."""
        return PersonalLibrary(path, path).describe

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
        if found.source == PERSONAL:
            source = next((p for p in self._personal.values() if p.holds(found)), None)

        def job() -> Path:
            if source is None:
                raise SearchError(f"{found.origin} is no longer searched")
            if install and self.needs_converter(found):
                self.easyeda.converter.install()
            return source.fetch(found, self.folder / "archives")

        return job

    def result(self, ident: str) -> Optional[Found]:
        return next((f for f in self.results if f.ident.lower() == ident.lower()), None)
