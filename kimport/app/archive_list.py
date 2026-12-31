"""The archives of the Import step that are in no library yet, kept from one start of kimport
to the next in ``archives.json``, next to the settings.

The histories of the libraries (``importing/catalog.py``) already remember the others. Only
the path of an archive and what the list shows are kept: the archive itself stays where it is.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

from kimport.files import atomic_write
from kimport.importing.catalog import ArchiveRow
from kimport.importing.sources import SourceInfo

FILE_NAME = "archives.json"


def to_keep(rows: List[ArchiveRow]) -> List[ArchiveRow]:
    return [r for r in rows if r.archive_path and not r.entries]


def dump(rows: List[ArchiveRow]) -> str:
    return json.dumps([{
        "archive": r.archive, "path": r.archive_path, "reference": r.reference,
        "source": r.source.source, "source_label": r.source.label,
        "distributor": r.source.distributor, "confidence": r.source.confidence,
        "analysis": r.analysis, "error": r.error} for r in to_keep(rows)],
        indent=2, ensure_ascii=False)


def _row(data: dict) -> ArchiveRow:
    def text(key: str) -> str:
        value = data.get(key)
        return value if isinstance(value, str) else ""

    path, confidence = text("path"), data.get("confidence")
    if not path:
        raise ValueError("no path")
    source = SourceInfo()
    if text("source"):
        source = SourceInfo(source=text("source"), label=text("source_label"),
                            distributor=text("distributor") or None,
                            confidence=confidence if isinstance(confidence, (int, float)) else 0.0)
    return ArchiveRow(archive=text("archive") or Path(path).name, archive_path=path,
                      reference=text("reference"), source=source, analysis=text("analysis"),
                      error=text("error"))


def load(folder: Path) -> List[ArchiveRow]:
    """The rows kept in ``folder``. What cannot be read is left out: at worst, the user adds
    the archive again."""
    try:
        data = json.loads((folder / FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = []
    for item in data if isinstance(data, list) else []:
        try:
            rows.append(_row(item))
        except (ValueError, AttributeError):
            pass
    return rows


def save(folder: Path, text: str) -> None:
    atomic_write(folder / FILE_NAME, text)
