"""Path variables of KiCad (``${KIPRJMOD}``, the ones of Preferences > Configure Paths): what a
path written in a library table or in a footprint leads to. Nothing here writes a file."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Dict, Optional

from kimport.kicad.env import config_dir

PROJECT = "KIPRJMOD"
_VARIABLE = re.compile(r"\$(?:\{(\w+)\}|\((\w+)\))")


def read(project_dir: Optional[Path] = None) -> Dict[str, str]:
    """Variables set by the user in KiCad. The ones of the system come first, as in KiCad."""
    out: Dict[str, str] = {}
    try:
        common = json.loads((config_dir() / "kicad_common.json").read_text(encoding="utf-8"))
        out.update({str(k): str(v) for k, v in (common["environment"]["vars"] or {}).items()})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    out.update(os.environ)
    out.pop(PROJECT, None)
    if project_dir:
        out[PROJECT] = os.path.abspath(project_dir)
    return out


def resolve(text: str, variables: Dict[str, str]) -> Optional[Path]:
    """Where a path of KiCad leads, or None if it uses an unknown variable. A relative path
    starts from the project."""
    for _ in range(5):                         # a variable may use another one
        names = [a or b for a, b in _VARIABLE.findall(text)]
        if not names:
            break
        if any(n not in variables for n in names):
            return None
        text = _VARIABLE.sub(lambda m: variables[m[1] or m[2]], text)
    else:
        return None
    path = Path(text.replace("\\", "/")).expanduser()
    if not path.is_absolute():
        if PROJECT not in variables:
            return None
        path = Path(variables[PROJECT], path)
    return Path(os.path.abspath(path))
