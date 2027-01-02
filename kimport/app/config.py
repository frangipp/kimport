"""Persistent kimport settings (a JSON file in the user's profile).

One KiCad project is open at a time (``project_dir``). It has its own libraries (``libraries``),
one of which is active: the active one receives the imports. What was set up for the other projects
waits in ``projects``, until :meth:`Config.open_project`.
"""

from __future__ import annotations

import copy
import json
import os
import platform
import shutil
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import ClassVar, Dict, List, Optional

from kimport.files import atomic_write, is_inside, norm_path
from kimport.kicad.env import downloads_dir
from kimport.libraries.library import Library
from kimport.libraries.profile import FORMER_MODELS, LibraryProfile, clean_library_name
from kimport.search.found import EASYEDA, KICAD
from kimport.standard.rules import BUILT_IN, KIMPORT, Values, clean, free_name


def config_path() -> Path:
    override = os.environ.get("KIMPORT_CONFIG")
    if override:
        return Path(override)
    if platform.system() == "Windows":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif platform.system() == "Darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "kimport" / "config.json"


@dataclass
class ProjectLibraries:
    """The libraries of a project that is not open."""
    libraries: List[LibraryProfile] = field(default_factory=list)
    active: str = ""


@dataclass
class Config:
    project_dir: str = ""                   # KiCad project: base of the relative 3D paths
    libraries: List[LibraryProfile] = field(default_factory=list)
    active: str = ""                        # name of the active library
    projects: Dict[str, ProjectLibraries] = field(default_factory=dict)   # folder -> the others
    policy: str = "replace"                 # replace | rename | skip
    kicad_cli: Optional[str] = None         # explicit path if not found automatically
    watch_dirs: List[str] = field(default_factory=lambda: [str(downloads_dir())])
    watch_pattern: str = "*.zip"
    # Sources of the search by part number, besides the libraries above.
    online_search: bool = True              # EasyEDA / LCSC
    kicad_search: bool = True               # the libraries that come with KiCad
    search_folders: Dict[str, bool] = field(default_factory=dict)  # path -> searched or not
    # Configurations of the Standardize step made by the user (see ``standard/rules.py``).
    standards: Dict[str, Values] = field(default_factory=dict)
    # What went wrong when the settings were read (to show to the user, not saved).
    problem: ClassVar[str] = ""
    # ``projects`` as it was in the file (not saved).
    _read_projects: ClassVar[Dict[str, ProjectLibraries]] = {}

    # ----------------------------------------------------------- projects
    def _project_key(self, folder: str) -> Optional[str]:
        """How the folder is written in ``projects``, if it is there."""
        return next((key for key in self.projects if same_folder(key, folder)), None)

    def knows_project(self, folder: str) -> bool:
        return same_folder(self.project_dir, folder) or self._project_key(folder) is not None

    def open_project(self, folder: str) -> None:
        """Show the libraries of this project: none if it is new for kimport. Libraries that were
        set up without a project go with the first one that is opened."""
        if same_folder(self.project_dir, folder):
            return
        key = self._project_key(folder)
        if key is None and not self.project_dir:
            self.project_dir = folder
            return
        if self.libraries:
            self.projects[self.project_dir] = ProjectLibraries(self.libraries, self.active)
        mine = ProjectLibraries() if key is None else self.projects.pop(key)
        self.project_dir, self.libraries, self.active = folder, mine.libraries, mine.active

    def every_profile(self) -> List[LibraryProfile]:
        """The libraries of all the projects."""
        return self.libraries + [p for other in self.projects.values() for p in other.libraries]

    # ----------------------------------------------------------- libraries
    def profile(self, name: Optional[str] = None) -> Optional[LibraryProfile]:
        """Named profile, or the active one (the first if ``active`` is unknown)."""
        name = self.known_name(name or self.active)
        for p in self.libraries:
            if p.name == name:
                return p
        return self.libraries[0] if self.libraries and name == self.known_name(self.active) else None

    def known_name(self, name: str) -> str:
        """The library this name is for: ``My Lib`` is ``My_Lib``, unless a library that was
        there before kimport has a space in its name."""
        clean_name = clean_library_name(name)
        same = [n for n in self.names() if clean_library_name(n) == clean_name]
        return name if name in same else same[0] if same else clean_name

    @property
    def configured(self) -> bool:
        p = self.profile()
        return bool(p and p.root)

    @property
    def project(self) -> Optional[Path]:
        return Path(self.project_dir) if self.project_dir else None

    def library(self, name: Optional[str] = None) -> Library:
        p = self.profile(name)
        if p is None:
            raise KeyError(f"unknown library: {name}")
        return Library(p, self.project)

    def all_libraries(self) -> Dict[str, Library]:
        return {p.name: Library(p, self.project) for p in self.libraries if p.root}

    def names(self) -> List[str]:
        return [p.name for p in self.libraries]

    def set_profile(self, profile: LibraryProfile, old_name: Optional[str] = None) -> None:
        """Add a profile, or replace one (looked up by its old name)."""
        key = old_name or profile.name
        for i, p in enumerate(self.libraries):
            if p.name == key:
                self.libraries[i] = profile
                break
        else:
            self.libraries.append(profile)
        if not self.active or self.active == key:
            self.active = profile.name

    # ----------------------------------------------------------- sources of the search
    def set_source(self, source: str, on: bool) -> None:
        """``source``: KICAD, EASYEDA, or a folder of ``search_folders``."""
        if source == KICAD:
            self.kicad_search = on
        elif source == EASYEDA:
            self.online_search = on
        elif source in self.search_folders:
            self.search_folders[source] = on
        else:
            raise KeyError(f"unknown source: {source}")

    def add_search_folder(self, path: str) -> str:
        """Search in this folder of libraries too, or in this ``.kicad_sym`` file. Returns why
        it is refused, if it is. That it exists is not checked here: a shared drive may be slow,
        or not connected for now."""
        return self._put_search_folder(path, None)

    def change_search_folder(self, old: str, path: str) -> str:
        """Put ``path`` in the place of ``old``. Returns why it is refused, if it is."""
        return self._put_search_folder(path, old)

    def _put_search_folder(self, written: str, old: Optional[str]) -> str:
        # Windows copies a path with quotes around it.
        path = Path(os.path.expandvars(written.strip().strip('"').strip())).expanduser()
        if not path.is_absolute():
            return f"Not a full path: {written.strip() or '(empty)'}"
        new, others = norm_path(path), {p: on for p, on in self.search_folders.items() if p != old}
        for other in others:
            if is_inside(new, norm_path(Path(other))):
                return f"Already searched: {path}" if new == norm_path(Path(other)) else (
                    f"Already searched with its sub-folders: {other}")
        out: Dict[str, bool] = {}
        for p, on in self.search_folders.items():
            if p == old:
                out[str(path)] = on
            elif not is_inside(norm_path(Path(p)), new):    # else the new folder holds it
                out[p] = on
        out.setdefault(str(path), True)
        self.search_folders = out
        return ""

    # ----------------------------------------------------------- standardization
    def standard_names(self) -> List[str]:
        """Built-in configurations first."""
        return [*BUILT_IN, *sorted(self.standards, key=str.lower)]

    def standard_of(self, profile: LibraryProfile) -> str:
        """The configuration a library follows (the default one if its own is gone)."""
        return profile.standard if profile.standard in self.standard_names() else KIMPORT

    def standard(self, profile: LibraryProfile) -> Values:
        name = self.standard_of(profile)
        return dict(BUILT_IN[name]) if name in BUILT_IN else clean(self.standards[name])

    # ----------------------------------------------------------- file
    @classmethod
    def from_dict(cls, data: Dict) -> "Config":
        data = dict(data)
        if "library_root" in data and "libraries" not in data:  # 0.1 format
            data["libraries"] = [{"name": data.get("library_name") or "MaLib",
                                  "root": data["library_root"]}] if data["library_root"] else []
            data["active"] = data.get("library_name") or "MaLib"
        known = {k: v for k, v in data.items() if k in {f.name for f in fields(cls)}}
        keys = {f.name for f in fields(LibraryProfile)}

        def profiles(saved) -> List[LibraryProfile]:
            return [LibraryProfile(**{"models": FORMER_MODELS,
                                      **{k: v for k, v in p.items() if k in keys}})
                    for p in saved if isinstance(p, dict)]

        known["libraries"] = profiles(known.get("libraries", []))
        others = known.get("projects")
        known["projects"] = {str(k): ProjectLibraries(profiles(v.get("libraries", [])),
                                                      str(v.get("active", "")))
                             for k, v in others.items() if isinstance(v, dict)
                             } if isinstance(others, dict) else {}
        saved = known.get("standards")
        known["standards"] = {str(k): clean(v) for k, v in saved.items() if k not in BUILT_IN
                              } if isinstance(saved, dict) else {}
        folders = known.get("search_folders")
        known["search_folders"] = {str(k): bool(v) for k, v in folders.items()
                                   } if isinstance(folders, dict) else {}
        cfg = cls(**known)
        for p, old in zip(cfg.libraries, [p for p in data.get("libraries", [])
                                          if isinstance(p, dict)]):
            cfg._convert_rules(p, old.get("standardize"))
        if cfg.libraries:
            cfg.active = cfg.profile(cfg.active).name      # the first one if it is unknown
        else:
            cfg.active = clean_library_name(cfg.active)
        cfg._read_projects = copy.deepcopy(cfg.projects)
        return cfg

    def _convert_rules(self, profile: LibraryProfile, rules) -> None:
        """Up to 0.8, each library had its own list of rules switched on or off."""
        values = clean(rules)
        if isinstance(rules, dict) and values != BUILT_IN[KIMPORT]:
            profile.standard = free_name(profile.name, self.standard_names())
            self.standards[profile.standard] = values

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "Config":
        """Read the settings. A damaged file is never lost nor ignored: it is set aside
        under another name, the last good copy is restored if there is one, and
        ``problem`` tells what happened."""
        path = path or config_path()
        try:
            return cls._read(path)
        except FileNotFoundError:
            return cls()               # first start
        except OSError as e:
            return cls()._with_problem(f"The settings cannot be read ({path}): {e}")
        except (ValueError, TypeError, AttributeError):
            pass
        aside = path.with_name(f"{path.stem}.damaged-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}")
        try:
            os.replace(path, aside)
        except OSError:
            aside = path
        text = f"The settings file was damaged. It is kept here: {aside}\n"
        try:
            cfg = cls._read(_backup_path(path))
            cfg.save(path)
            return cfg._with_problem(text + "The previous settings were restored.")
        except (OSError, ValueError, TypeError, AttributeError):
            return cls()._with_problem(text + "kimport starts with empty settings. The files "
                                              "of your libraries were not touched.")

    @classmethod
    def _read(cls, path: Path) -> "Config":
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not a settings file")
        return cls.from_dict(data)

    def _with_problem(self, text: str) -> "Config":
        self.problem = text
        return self

    def save(self, path: Optional[Path] = None) -> Path:
        """Write the settings; the previous version stays in ``config.json.bak``."""
        path = path or config_path()
        self._keep_other_projects(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            shutil.copy2(path, _backup_path(path))
        atomic_write(path, json.dumps(asdict(self), indent=2, ensure_ascii=False))
        self._read_projects = copy.deepcopy(self.projects)
        return path

    def _keep_other_projects(self, path: Path) -> None:
        """Another window of kimport, opened from another project, may have written its libraries
        since this file was read."""
        try:
            disk = self._read(path)
        except (OSError, ValueError, TypeError, AttributeError):
            return
        if disk.libraries:
            disk.projects[disk.project_dir] = ProjectLibraries(disk.libraries, disk.active)
        for folder, theirs in disk.projects.items():
            if not folder or same_folder(folder, self.project_dir):
                continue
            key = self._project_key(folder)
            if key is None:
                self.projects[folder] = theirs
            elif self.projects[key] == self._read_projects.get(key):    # not changed here
                self.projects[key] = theirs


def same_folder(a: str, b: str) -> bool:
    return a == b or bool(a and b) and norm_path(Path(a)) == norm_path(Path(b))


def _backup_path(path: Path) -> Path:
    return path.with_name(path.name + ".bak")
