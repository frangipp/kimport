"""Persistent kimport settings (a JSON file in the user's profile).

One KiCad project at a time (``project_dir``) and several libraries
(``libraries``), one of which is active: the active one receives the imports.
"""

from __future__ import annotations

import json
import os
import platform
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .kicad_env import downloads_dir
from .library import Library, LibraryProfile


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

    # ----------------------------------------------------------- libraries
    def profile(self, name: Optional[str] = None) -> Optional[LibraryProfile]:
        """Named profile, or the active one (the first if ``active`` is unknown)."""
        name = name or self.active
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

    # ----------------------------------------------------------- file
    @classmethod
    def from_dict(cls, data: Dict) -> "Config":
        data = dict(data)
        if "library_root" in data and "libraries" not in data:  # 0.1 format
            data["libraries"] = [{"name": data.get("library_name") or "MaLib",
                                  "root": data["library_root"]}] if data["library_root"] else []
            data["active"] = data.get("library_name") or "MaLib"
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        fields = LibraryProfile.__dataclass_fields__
        known["libraries"] = [LibraryProfile(**{k: v for k, v in p.items() if k in fields})
                              for p in known.get("libraries", []) if isinstance(p, dict)]
        cfg = cls(**known)
        if cfg.libraries and cfg.profile(cfg.active) is None:
            cfg.active = cfg.libraries[0].name
        return cfg

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "Config":
        path = path or config_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        return cls.from_dict(data) if isinstance(data, dict) else cls()

    def save(self, path: Optional[Path] = None) -> Path:
        path = path or config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        return path
