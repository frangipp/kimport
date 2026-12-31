"""Detects where an archive comes from (model provider and distributor).

Each detector is a declarative list of weighted clues. Adding a source means adding
an entry to ``DETECTORS``. The source with the best score wins. Below the threshold
the source is ``generic``: the import still works, only the origin label is missing.

The signatures come from looking at public archives and existing tools. They still
have to be confirmed on real archives (see tests/test_corpus.py).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from kimport.importing.archive import Inventory

# Written by kimport in the archives it makes itself (see ``kimport/search``).
ORIGIN_FILE = "kimport-origin.json"

Check = Callable[["Context"], bool]


@dataclass
class Context:
    archive_name: str
    inv: Inventory
    _text: Optional[str] = None

    @property
    def paths(self) -> List[str]:
        return [self.inv.rel(p).lower() for p in self.inv.all_files]

    @property
    def text(self) -> str:
        """Concatenation (bounded) of the CAD text files and the notices."""
        if self._text is None:
            chunks = []
            for p in self.inv.all_files:
                if p.suffix.lower() in (".kicad_sym", ".kicad_mod", ".lib", ".dcm", ".mod",
                                        ".txt", ".htm", ".html", ".md", ".xml", ".json"):
                    try:
                        chunks.append(p.read_text(encoding="utf-8", errors="replace")[:200_000])
                    except OSError:
                        pass
            self._text = "\n".join(chunks).lower()
        return self._text


@dataclass
class SourceInfo:
    source: str = "generic"           # model provider: samacsys, snapeda, ...
    label: str = "Unknown source"
    distributor: Optional[str] = None  # original distributor: mouser, farnell, ...
    confidence: float = 0.0
    evidence: List[str] = field(default_factory=list)

    @property
    def display(self) -> str:
        """Displayed label, e.g. "SamacSys / Component Search Engine (mouser)"."""
        return self.label + (f" ({self.distributor})" if self.distributor else "")


def _name(pattern: str) -> Check:
    rx = re.compile(pattern, re.I)
    return lambda c: bool(rx.search(c.archive_name))


def _path(pattern: str) -> Check:
    rx = re.compile(pattern, re.I)
    return lambda c: any(rx.search(p) for p in c.paths)


def _text(*needles: str) -> Check:
    return lambda c: any(n.lower() in c.text for n in needles)


# (identifier, label, [(weight, description, test)])
DETECTORS: List[Tuple[str, str, List[Tuple[float, str, Check]]]] = [
    ("samacsys", "SamacSys / Component Search Engine", [
        (0.5, "archive name LIB_<ref>.zip", _name(r"^lib_.+\.zip$")),
        (0.3, "KiCad/ + 3D/ folders", lambda c: any("/kicad/" in "/" + p for p in c.paths)
            and any(p.startswith("3d/") or "/3d/" in p for p in c.paths)),
        (0.3, ".epw file (Library Loader)", _path(r"\.epw$")),
        (0.4, "mentions SamacSys / componentsearchengine", _text("samacsys", "componentsearchengine")),
        (0.2, "Manufacturer_Name / Manufacturer_Part_Number fields",
         _text("manufacturer_name", "manufacturer_part_number")),
    ]),
    ("ultralibrarian", "Ultra Librarian", [
        (0.5, "archive name ul_<ref>.zip", _name(r"^ul_.+\.zip$")),
        (0.4, "KiCADv6 / KiCAD folder", _path(r"(^|/)kicad(v\d+)?/")),
        (0.5, "symbol file named after the date of the download",
         _path(r"(^|/)\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.(kicad_sym|lib)$")),
        (0.5, "mentions Ultra Librarian", _text("ultra librarian", "ultralibrarian")),
        (0.2, "folders for other EDA tools", _path(r"(^|/)(altium|eagle|orcad|pads|allegro)[^/]*/")),
    ]),
    ("snapeda", "SnapEDA / SnapMagic", [
        (0.6, "mentions SnapEDA / SnapMagic", _text("snapeda", "snapmagic")),
        (0.3, "how-to-import notice", _path(r"how-to-import")),
        (0.2, "archive name contains snapeda", _name(r"snap(eda|magic)")),
    ]),
    ("octopart", "Octopart / Nexar", [
        (0.6, "mentions Octopart / Nexar", _text("octopart", "nexar")),
        (0.2, "archive name contains octopart", _name(r"octopart")),
    ]),
    ("easyeda", "EasyEDA / LCSC", [
        (0.6, "mentions LCSC / EasyEDA", _text("lcsc", "easyeda", "jlcpcb")),
    ]),
]

THRESHOLD = 0.45
KICAD_LABEL = "KiCad libraries"
PERSONAL_LABEL = "Personal libraries"

# Distributor deduced from the symbol properties (SamacSys adds the part number
# of the distributor used for the download).
DISTRIBUTORS = [
    ("mouser", ("mouser part number", "mouser price/stock", "mouser.com")),
    ("farnell", ("farnell", "element14", "newark")),
    ("rs", ("rs part number", "rs-online", "rs components")),
    ("digikey", ("digi-key", "digikey")),
    ("arrow", ("arrow part number", "arrow.com")),
    ("tme", ("tme.eu",)),
    ("lcsc", ("lcsc",)),
]


def detect(archive_name: str, inv: Inventory) -> SourceInfo:
    ctx = Context(archive_name=archive_name, inv=inv)
    best = SourceInfo()
    for ident, label, checks in DETECTORS:
        score, ev = 0.0, []
        for weight, desc, test in checks:
            try:
                if test(ctx):
                    score += weight
                    ev.append(desc)
            except Exception:  # a faulty clue must not block the import
                continue
        score = min(score, 1.0)
        if score > best.confidence:
            best = SourceInfo(ident, label, None, score, ev)
    if best.confidence < THRESHOLD:
        best = SourceInfo(evidence=best.evidence, confidence=best.confidence)
    for dist, needles in DISTRIBUTORS:
        if any(n in ctx.text for n in needles):
            best.distributor = dist
            break
    return best


@dataclass
class Origin:
    """What an archive made by kimport says of itself."""
    source: SourceInfo
    reference: str
    note: str = ""                    # for the user


def declared(inv: Inventory) -> Optional[Origin]:
    """None for an archive that was not made by kimport. Its content is only shown: an
    archive that lies about it gains nothing."""
    path = inv.root / ORIGIN_FILE
    if path not in inv.all_files:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ident, reference, note = (data.get(k) for k in ("source", "reference", "note"))
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(ident, str) or not isinstance(reference, str) or not reference.strip() \
            or label_for(ident) == SourceInfo().label:
        return None
    distributor = "lcsc" if ident == "easyeda" else None
    return Origin(SourceInfo(ident, label_for(ident), distributor, 1.0, ["found by kimport"]),
                  reference.strip()[:100], note[:300] if isinstance(note, str) else "")


def label_for(ident: str) -> str:
    """Label of a source from its identifier (old histories)."""
    if ident == "kicad":
        return KICAD_LABEL
    if ident == "personal":
        return PERSONAL_LABEL
    for i, label, _ in DETECTORS:
        if i == ident:
            return label
    return SourceInfo().label


def guess_reference(archive_name: str) -> str:
    """Likely reference, from the archive name (LIB_xxx.zip, ul_xxx.zip...)."""
    stem = Path(archive_name).stem
    stem = re.sub(r"^(lib_|ul_)", "", stem, flags=re.I)
    stem = re.sub(r"(_kicad|-kicad|\(\d+\))$", "", stem, flags=re.I)
    return stem.strip(" _-")
