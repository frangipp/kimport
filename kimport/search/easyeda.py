"""Search in the parts of LCSC drawn by EasyEDA.

This is the API that the EasyEDA editor uses. It is public but not documented, so it may change
without notice: everything that depends on it is in this module, and the user can switch this
source off (``Config.online_search``). An answer is never trusted to have the expected shape.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any, List

from kimport.search import web
from kimport.search.converter import Converter
from kimport.search.found import (EASYEDA, Found, SearchError, best, key, write_archive)

SEARCH_URL = "https://easyeda.com/api/components/search"
PRODUCT_URL = "https://www.lcsc.com/product-detail/{}.html"
# EasyEDA asks to name its library as the source, with these two addresses.
TERMS = "https://easyeda.com/page/legal"
NOTE = ("source: JLCEDA/EasyEDA Official Library, https://lceda.cn/ and https://easyeda.com. Not "
        "verified by the manufacturer: compare the pins and pads with the datasheet. For a "
        f"commercial product, read the terms of EasyEDA first: {TERMS}")
_CHINESE = re.compile(r"\s*\([^()]*[\u4e00-\u9fff][^()]*\)$")     # "TI(德州仪器)"
_LCSC = re.compile(r"C\d{1,12}")


class EasyEda:
    label = "EasyEDA / LCSC"

    def __init__(self, tools: Path):
        self.converter = Converter(tools)

    def search(self, text: str) -> List[Found]:
        # type 3, doctype 2: the symbols of the LCSC library, each with its footprint.
        answer = web.fetch_json(SEARCH_URL, [("type", 3), ("doctype[]", 2), ("wd", text),
                                             ("returnListStyle", "classifyarr")])
        lists = _get(answer, "result", "lists")
        if not isinstance(lists, dict):
            raise SearchError("unexpected answer from EasyEDA: its API may have changed")
        parts = lists.get("lcsc")
        found = [_found(p) for p in parts] if isinstance(parts, list) else []
        return best(text, [f for f in found if f is not None and _about(text, f)])

    def fetch(self, found: Found, folder: Path) -> Path:
        with tempfile.TemporaryDirectory(prefix="kimport_easyeda_") as tmp:
            work = Path(tmp)
            self.converter.convert(found.ident, work)
            files = {p.relative_to(work).as_posix(): p for p in sorted(work.rglob("*"))
                     if p.suffix.lower() in (".kicad_sym", ".kicad_mod", ".step", ".wrl")}
            return write_archive(folder, found, NOTE, files)


def _get(data: Any, *path: str) -> Any:
    for name in path:
        data = data.get(name) if isinstance(data, dict) else None
    return data


def _text(*values: Any) -> str:
    """The first text that says something."""
    return next((v.strip() for v in values if isinstance(v, str)
                 and v.strip(" -").lower() not in ("", "null")), "")


def _tags(part: Any) -> list:
    tags = _get(part, "tags")
    return tags if isinstance(tags, list) else []


def _found(part: Any) -> Any:
    fields = _get(part, "dataStr", "head", "c_para") or {}
    number = _text(_get(part, "lcsc", "number"), _get(fields, "Supplier Part"))
    reference = _text(_get(fields, "Manufacturer Part"), _get(part, "title"))
    if not _LCSC.fullmatch(number) or not reference:
        return None
    return Found(EASYEDA, number, reference, origin=f"EasyEDA: {number}",
                 manufacturer=_CHINESE.sub("", _text(_get(fields, "Manufacturer"))),
                 package=_text(_get(fields, "package")),
                 description=_text(_get(part, "description"), *_tags(part)),
                 page=PRODUCT_URL.format(number),
                 contents="symbol, footprint, 3D if any")


def _about(text: str, found: Found) -> bool:
    """EasyEDA also answers with parts that only look like the one wanted."""
    return key(text) in key(found.reference) or key(text) == key(found.ident)
