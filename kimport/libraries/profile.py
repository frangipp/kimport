"""Settings of one library (name, folder, layout, KiCad integration), and how paths are
shown to the user. Nothing here reads or writes a file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional

from kimport.kicad import items as ki
from kimport.kicad.tables import SCOPES
from kimport.standard.rules import KIMPORT

DEFAULT_LAYOUT = {
    "symbols": "{name}.kicad_sym",
    "footprints": "{name}.pretty",
    "models": "{name}.3dshapes",            # as KiCad names them
}
FORMER_MODELS = "{name}3D"                  # up to 0.10.7
SIDE_BY_SIDE, BY_TYPE, OWN_FOLDER = "Side by side", "By type", "One folder per library"
# The usual ways to arrange a library. Any other one is "custom".
LAYOUTS: Dict[str, Dict[str, str]] = {
    SIDE_BY_SIDE: DEFAULT_LAYOUT,
    BY_TYPE: {                                 # like the packages of KiCad
        "symbols": "symbols/{name}.kicad_sym",
        "footprints": "footprints/{name}.pretty",
        "models": "3dmodels/{name}.3dshapes",
    },
    OWN_FOLDER: {
        "symbols": "{name}/{name}.kicad_sym",
        "footprints": "{name}/{name}.pretty",
        "models": "{name}/{name}.3dshapes",
    },
}


def clean_library_name(name: str) -> str:
    """The one name of a library: in the settings, in KiCad (tables and
    ``Name:footprint`` links), in the file names and in the history. Characters KiCad
    does not accept, spaces included, become ``_``. An empty name stays empty
    (reported by :meth:`LibraryProfile.problems`)."""
    return ki.sanitize_name(name) if name.strip() else ""


@dataclass
class LibraryProfile:
    """Settings of one library (serialised in config.json). To change the name, build a
    new profile (``dataclasses.replace``): it is cleaned at construction."""
    name: str = "MyLib"
    root: str = ""
    symbols: str = DEFAULT_LAYOUT["symbols"]
    footprints: str = DEFAULT_LAYOUT["footprints"]
    models: str = DEFAULT_LAYOUT["models"]
    # KiCad integration: registered or not, in the project (local) or global
    # table, and pinned as a favourite.
    kicad: bool = True
    scope: str = "project"
    favorite: bool = True
    # Configuration of the Standardize step that the library follows (``standard/rules.py``).
    standard: str = KIMPORT
    # Of a library that was there before kimport: its name in KiCad, kept as it is (it may have
    # spaces), and its 3D folder as its footprints write it ("${MYLIBS}/3d"; empty: relative to
    # the project).
    kicad_name: str = ""
    model_path: str = ""

    def __post_init__(self):
        if not self.name or self.name != self.kicad_name:
            self.name = clean_library_name(self.name)

    def layout_name(self) -> str:
        """Its layout in ``LAYOUTS``, or an empty text."""
        mine = {k: getattr(self, k).strip() for k in DEFAULT_LAYOUT}
        return next((name for name, lay in LAYOUTS.items() if lay == mine), "")

    def layout(self) -> Dict[str, str]:
        """Paths relative to the root, with ``{name}`` replaced."""
        return {k: getattr(self, k).replace("{name}", self.name).strip().replace("\\", "/")
                for k in DEFAULT_LAYOUT}

    def problems(self) -> List[str]:
        """Configuration errors (empty list when everything is fine)."""
        out = []
        if self.scope not in SCOPES:
            out.append(f"unknown scope: {self.scope}")
        if not self.name:
            out.append("the library name is empty")
        if not self.root.strip():
            out.append("no library folder selected")
        lay = self.layout()
        for key, label in (("symbols", "symbol file"), ("footprints", "footprint folder"),
                           ("models", "3D model folder")):
            p = PurePosixPath(lay[key])
            if (not p.parts or p.is_absolute() or ":" in lay[key] or ".." in p.parts
                    or "." in lay[key].split("/")):
                out.append(f"{label}: a path relative to the root folder is expected "
                           f"(not \".\", \"..\" or the root itself)")
            elif p.parts[0].lower() == ".kimport":
                out.append(f"{label}: the .kimport folder is reserved for kimport")
        if not lay["symbols"].endswith(".kicad_sym"):
            out.append("the symbol file must end with .kicad_sym")
        if not lay["footprints"].endswith(".pretty"):
            out.append("the footprint folder must end with .pretty")
        paths = [PurePosixPath(v.lower()) for v in lay.values()]
        if len(set(paths)) < 3:
            out.append("symbols, footprints and 3D models need distinct paths")
        elif any(a != b and a in b.parents for a in paths for b in paths):
            out.append("a path cannot be inside another one "
                       "(symbols, footprints, 3D models)")
        return out


PROJECT_VAR = "${KIPRJMOD}"  # KiCad variable: folder of the open project


def display_path(p, project_dir: Optional[Path] = None) -> str:
    """Path shown to the user: relative to the project with KiCad's
    ``${KIPRJMOD}`` variable when possible (only the project path stays absolute)."""
    if not p:
        return ""
    absolute = Path(os.path.abspath(Path(p).expanduser()))
    if project_dir:
        try:
            rel = os.path.relpath(absolute, os.path.abspath(project_dir))
        except ValueError:  # Windows: different drives
            return absolute.as_posix()
        rel = Path(rel).as_posix()
        return PROJECT_VAR if rel == "." else f"{PROJECT_VAR}/{rel}"
    return absolute.as_posix()


def expand_path(text: str, project_dir: Optional[Path] = None) -> str:
    """Inverse of display_path: replaces ``${KIPRJMOD}`` with the project folder."""
    text = text.strip()
    if text.startswith(PROJECT_VAR) and project_dir:
        rest = text[len(PROJECT_VAR):].lstrip("/\\")
        return os.path.normpath(os.path.join(os.path.abspath(project_dir), rest))
    return text


def layout_tree(profile: LibraryProfile, project_dir: Optional[Path] = None) -> List[str]:
    """Layout the profile will produce, as text, folders then files, in
    alphabetical order:

        ${KIPRJMOD}/../Libraries/
        ├── .kimport/
        ├── MyLib.3dshapes/
        ├── MyLib.pretty/
        └── MyLib.kicad_sym
    """
    lay = profile.layout()
    tree: Dict[str, dict] = {}
    for rel, is_dir in ((lay["symbols"], False), (lay["footprints"], True),
                        (lay["models"], True), (".kimport", True)):
        parts = [p for p in rel.split("/") if p]
        node = tree
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            node = node.setdefault(part + ("/" if (is_dir or not last) else ""), {})
    root = display_path(profile.root, project_dir).rstrip("/") if profile.root else "<root folder>"
    lines = [root + "/"]

    def walk(node: Dict[str, dict], prefix: str) -> None:
        # Like the Windows file explorer: folders first, then files, each in
        # alphabetical order.
        keys = sorted(node, key=lambda k: (not k.endswith("/"), k.lower()))
        for i, key in enumerate(keys):
            last = i == len(keys) - 1
            lines.append(prefix + ("└── " if last else "├── ") + key)
            walk(node[key], prefix + ("    " if last else "│   "))

    walk(tree, "")
    return lines
