"""Small file helpers: atomic writes, path comparison, free names, checksums."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".kimport-tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def norm_path(p: Path) -> str:
    return os.path.normcase(os.path.abspath(p))


def is_inside(child: str, parent: str) -> bool:
    """``child`` (normalised) is ``parent`` or lies inside it."""
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def free_path(p: Path) -> Path:
    i = 1
    while True:
        cand = p.with_name(f"{p.stem}_{i}{p.suffix}")
        if not cand.exists():
            return cand
        i += 1


def file_sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
