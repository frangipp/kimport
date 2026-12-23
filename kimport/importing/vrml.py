"""The size of a VRML model (.wrl)."""

from __future__ import annotations

import re
from pathlib import Path

METRES = 393.7008       # a metre in tenths of an inch, the unit KiCad reads VRML files in
LARGEST = 0.1           # 10 cm if in metres, 0.25 mm if in tenths of an inch

_POINTS = re.compile(r"\bCoordinate3?\s*\{\s*point\s*\[([^\]]*)\]")
_SCALE = re.compile(r"\bscale(Factor)?\s+[-+.\d]")


def scale_of(path: Path) -> float:
    """Scale to give to the model in the footprint. Some CAD tools write metres, as the VRML
    standard asks: without a scale, KiCad would draw a component too small to be seen."""
    text = path.read_text(encoding="latin-1")
    if _SCALE.search(text):             # the file has its own scale: not guessed
        return 1.0
    low, high = [float("inf")] * 3, [float("-inf")] * 3
    try:
        for block in _POINTS.finditer(text):
            values = [float(v) for v in block.group(1).replace(",", " ").split()]
            for axis in range(3):
                along = values[axis::3]
                if along:
                    low[axis] = min(low[axis], min(along))
                    high[axis] = max(high[axis], max(along))
    except ValueError:
        return 1.0
    size = max(h - l for h, l in zip(high, low))
    return METRES if 0 < size < LARGEST else 1.0
