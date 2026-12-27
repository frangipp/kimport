"""What a source answers to a search, and the archive made from it.

A source (``own.py``, ``personal.py``, ``kicad_libs.py``, ``easyeda.py``) has a ``label`` and two methods:
``search(text)`` returns :class:`Found` results, ``fetch(found, folder)`` writes an archive
and returns its path. This archive is then imported like any other.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Union

from kimport.importing.sources import ORIGIN_FILE
from kimport.kicad.items import sanitize_name

LIBRARY, PERSONAL, KICAD, EASYEDA = "library", "personal", "kicad", "easyeda"
ORDER = (LIBRARY, PERSONAL, KICAD, EASYEDA)      # for the same part number
MAX_RESULTS = 50                        # for one source


class SearchError(Exception):
    """A source cannot answer. The text is shown to the user."""


@dataclass(frozen=True)
class Found:
    source: str                         # LIBRARY, PERSONAL, KICAD or EASYEDA
    ident: str                          # how the source names it: "Timer:NE555P", "C7950"
    reference: str
    origin: str = ""                    # where it is, for the user
    manufacturer: str = ""
    package: str = ""
    description: str = ""
    datasheet: str = ""
    page: str = ""                      # where to see it: address of a web page, or a file
    contents: str = ""                  # "symbol, footprint, 3D"
    date: float = 0                     # last change of its file, if the user may change it


def key(text: str) -> str:
    """Letters and digits only: people leave out the dashes of a part number."""
    return re.sub(r"[\W_]", "", text).lower()


def matches(text: str, name: str) -> bool:
    wanted = key(text)
    return bool(wanted) and wanted in key(name)


def rank(text: str, found: Found) -> tuple:
    """Sort key: the exact part number first, then the ones that start like it."""
    wanted, name = key(text), key(found.reference)
    near = 0 if name == wanted else 1 if name.startswith(wanted) else 2
    return near, ORDER.index(found.source), len(name), name


def best(text: str, results: List[Found]) -> List[Found]:
    return sorted(results, key=lambda f: rank(text, f))[:MAX_RESULTS]


def archive_name(found: Found) -> str:
    """Name of the archive made from a result: always the same for the same component."""
    start = {EASYEDA: "LCSC", PERSONAL: "Library"}.get(found.source, "KiCad")
    ident = found.ident.split(f":{found.reference}")[0]     # C7950, or the library
    return sanitize_name(f"{start}_{ident}_{found.reference}") + ".zip"


def write_archive(folder: Path, found: Found, note: str,
                  files: Dict[str, Union[str, bytes, Path]]) -> Path:
    """Zip of ``files`` (name in the archive: text, bytes or path), with a small file that
    tells kimport where it comes from."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / archive_name(found)
    tmp = path.with_name(path.name + ".kimport-tmp")
    origin = {"source": found.source, "reference": found.reference, "id": found.ident,
              "note": note}
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(ORIGIN_FILE, json.dumps(origin, indent=2, ensure_ascii=False))
        for member, content in files.items():
            if isinstance(content, Path):
                z.write(content, member)
            else:
                z.writestr(member, content)
    os.replace(tmp, path)
    return path
