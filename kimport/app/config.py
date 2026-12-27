"""Persistent kimport settings (a JSON file in the user's profile).

One KiCad project at a time (``project_dir``) and several libraries
(``libraries``), one of which is active: the active one receives the imports.
"""

from __future__ import annotations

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
from kimport.libraries.profile import LibraryProfile, clean_library_name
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
class Config:
    project_dir: str = ""                   # KiCad project: base of the relative 3D paths
    libraries: List[LibraryProfile] = field(default_factory=list)
    active: str = ""                        # name of the active library
    policy: str = "replace"                 # replace | rename | skip
    kicad_cli: Optional[str] = None         # explicit path if not found automatically
    watch_dirs: List[str] = field(default_factory=lambda: [str(downloads_dir())])
    watch_pattern: str = "*.zip"
    # Sources of the search by part number, besides the libraries above.
    online_search: bool = True              # EasyEDA / LCSC
    kicad_search: bool = True               # the libraries that come with KiCad
    search_folders: Dict[str, bool] = field(default_factory=dict)  # folder -> searched or not
    # Configurations of the Standardize step made by the user (see ``standard/rules.py``).
    standards: Dict[str, Values] = field(default_factory=dict)
    # What went wrong when the settings were read (to show to the user, not saved).
    problem: ClassVar[str] = ""

    # ----------------------------------------------------------- libraries
    def profile(self, name: Optional[str] = None) -> Optional[LibraryProfile]:
        """Named profile, or the active one (the first if ``active`` is unknown)."""
        name = clean_library_name(name) if name else self.active
        for p in self.libraries:
            if p.name == name:
                return p
        return self.libraries[0] if self.libraries and name == self.active else None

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

    def add_search_folder(self, folder: str) -> str:
        """Search in the libraries of this folder too. Returns why it is refused, if it is."""
        path = Path(folder).expanduser()
        if not path.is_absolute() or not path.is_dir():
            return f"{folder} is not the full path of a folder"
        new = norm_path(path)
        for old in list(self.search_folders):
            if is_inside(new, norm_path(Path(old))):
                self.search_folders[old] = True
                return "" if new == norm_path(Path(old)) else f"{old} is searched with its " \
                    f"sub-folders: {folder} is in it already"
            if is_inside(norm_path(Path(old)), new):        # the new folder holds it
                del self.search_folders[old]
        self.search_folders[str(path)] = True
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
        known["libraries"] = [LibraryProfile(**{k: v for k, v in p.items() if k in keys})
                              for p in known.get("libraries", []) if isinstance(p, dict)]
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
        cfg.active = clean_library_name(cfg.active)
        if cfg.libraries and cfg.profile(cfg.active) is None:
            cfg.active = cfg.libraries[0].name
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
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            shutil.copy2(path, _backup_path(path))
        atomic_write(path, json.dumps(asdict(self), indent=2, ensure_ascii=False))
        return path


def _backup_path(path: Path) -> Path:
    return path.with_name(path.name + ".bak")
