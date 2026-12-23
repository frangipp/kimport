"""Safe archive extraction and inventory of the CAD files.

Archives come from the internet, so they are treated as untrusted:
* absolute paths and paths containing ``..`` are refused (zip slip);
* total size, size per file and number of entries are limited (zip bomb);
* no file is ever executed, and only known formats are kept.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Dict, List

MAX_ENTRIES = 2000
MAX_FILE_BYTES = 200 * 1024 * 1024      # 200 MB (some STEP files are big)
MAX_TOTAL_BYTES = 500 * 1024 * 1024     # 500 MB
MAX_RATIO = 200                          # suspicious compression ratio

KIND_BY_EXT = {
    ".kicad_sym": "symbol",
    ".kicad_mod": "footprint",
    ".lib": "legacy_symbol",
    ".dcm": "legacy_doc",
    ".mod": "legacy_footprint",
    ".step": "model",
    ".stp": "model",
    ".wrl": "model_wrl",
}


class ArchiveError(Exception):
    pass


@dataclass
class Inventory:
    """Useful files found in an extracted archive."""

    root: Path
    all_files: List[Path] = field(default_factory=list)
    by_kind: Dict[str, List[Path]] = field(default_factory=dict)

    def of(self, kind: str) -> List[Path]:
        return self.by_kind.get(kind, [])

    def rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    @property
    def has_cad(self) -> bool:
        return bool(self.of("symbol") or self.of("footprint")
                    or self.of("legacy_symbol") or self.of("legacy_footprint"))


def _check_member(info: zipfile.ZipInfo) -> PurePosixPath:
    name = info.filename.replace("\\", "/")
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or (p.parts and ":" in p.parts[0]):
        raise ArchiveError(f"unsafe path in the archive: {info.filename!r}")
    if info.file_size > MAX_FILE_BYTES:
        raise ArchiveError(f"file too large in the archive: {info.filename!r}")
    if info.compress_size and info.file_size / max(info.compress_size, 1) > MAX_RATIO \
            and info.file_size > 10 * 1024 * 1024:
        raise ArchiveError(f"suspicious compression ratio: {info.filename!r}")
    return p


def extract_zip(zip_path: Path, dest: Path, _depth: int = 0) -> None:
    """Safely extract ``zip_path`` into ``dest`` (which must be empty).

    Nested zips (common with some vendors) are extracted into a subfolder of
    the same name, one level deep only.
    """
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        raise ArchiveError(f"unreadable archive: {zip_path.name} ({e})") from e
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ArchiveError("too many files in the archive")
        total = 0
        for info in infos:
            rel = _check_member(info)
            if info.is_dir():
                continue
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise ArchiveError("archive too large once extracted")
            target = dest.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                remaining = MAX_FILE_BYTES
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ArchiveError(f"file too large: {info.filename!r}")
                    out.write(chunk)
            if _depth == 0 and target.suffix.lower() == ".zip":
                sub = target.with_suffix("")
                sub.mkdir(exist_ok=True)
                extract_zip(target, sub, _depth + 1)


def inventory(root: Path) -> Inventory:
    inv = Inventory(root=root)
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        inv.all_files.append(p)
        kind = KIND_BY_EXT.get(p.suffix.lower())
        # A ".lib" is a legacy KiCad symbol only if it has the matching header.
        if kind == "legacy_symbol" and not _starts_with(p, b"EESchema-LIBRARY"):
            kind = None
        if kind == "legacy_footprint" and not _starts_with(p, b"PCBNEW-LibModule"):
            kind = None
        if kind:
            inv.by_kind.setdefault(kind, []).append(p)
    # A .pretty folder may hold .kicad_mod files: rglob already covers them.
    return inv


def _starts_with(p: Path, magic: bytes) -> bool:
    try:
        with open(p, "rb") as f:
            return f.read(len(magic) + 3).lstrip(b"\xef\xbb\xbf").startswith(magic)
    except OSError:
        return False
