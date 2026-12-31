"""Turns an EasyEDA component into KiCad files, with ``easyeda2kicad``.

https://github.com/uPesy/easyeda2kicad.py is a separate program under the AGPL-3.0 licence,
while kimport is under the MIT licence: it is neither shipped with kimport nor imported by it.
It is downloaded once from PyPI, when the user agrees, and run as another process. Its version
and its checksum are fixed here, so nothing else than the tested file is ever run.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from kimport.search import web
from kimport.search.found import SearchError

VERSION = "1.0.1"
URL = ("https://files.pythonhosted.org/packages/47/be/"
       "9be36eb493d6a8eef8b8e73957e83d75f064b97d6abb1dcdfb3537b4f056/"
       "easyeda2kicad-1.0.1-py3-none-any.whl")
SHA256 = "b5a460650c5dd0af35a70658f433f63355fdbdf2c2b9e3bc411bc11ea98d06ed"
TIMEOUT = 180                           # seconds, downloads of the 3D model included
_RUN = ("import sys; sys.path.insert(0, sys.argv.pop(1)); "
        "from easyeda2kicad.__main__ import main; sys.exit(main(sys.argv[1:]))")


class Converter:
    def __init__(self, tools: Path):
        self.folder = tools / f"easyeda2kicad-{VERSION}"

    @property
    def installed(self) -> bool:
        return (self.folder / "easyeda2kicad" / "__main__.py").is_file()

    def install(self) -> None:
        wheel = web.fetch(URL)
        if hashlib.sha256(wheel).hexdigest() != SHA256:
            raise SearchError("the file of easyeda2kicad is not the expected one: not installed")
        self.folder.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="new_", dir=self.folder.parent))
        try:
            with zipfile.ZipFile(io.BytesIO(wheel)) as z:   # checked above: a trusted file
                z.extractall(tmp)
            if self.folder.exists():                        # left incomplete
                shutil.rmtree(self.folder)
            os.replace(tmp, self.folder)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def convert(self, lcsc: str, folder: Path) -> None:
        """Write the symbol, the footprint and the 3D model of ``lcsc`` ("C7950") in
        ``folder``."""
        kwargs = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            # -I: nothing is loaded from the current folder nor from the settings of Python.
            proc = subprocess.run(
                [_python(), "-I", "-X", "utf8", "-c", _RUN, str(self.folder),
                 f"--lcsc_id={lcsc}", "--full", "--overwrite", f"--output={folder / 'part'}"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                errors="replace", cwd=folder, timeout=TIMEOUT, **kwargs)
        except subprocess.TimeoutExpired as e:
            raise SearchError(f"no answer from EasyEDA for {lcsc} after {TIMEOUT} s") from e
        except OSError as e:
            raise SearchError(f"easyeda2kicad cannot be started: {e}") from e
        if not any(folder.rglob("*.kicad_sym")) and not any(folder.rglob("*.kicad_mod")):
            lines = [line for line in (proc.stderr or proc.stdout).splitlines() if line.strip()]
            raise SearchError(f"easyeda2kicad could not convert {lcsc}"
                              + (f": {lines[-1][:300]}" if lines else ""))


def _python() -> str:
    """The Python that runs kimport. In KiCad it is ``pythonw.exe``, which has no output."""
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console if exe.name.lower() == "pythonw.exe" and console.is_file() else exe)
