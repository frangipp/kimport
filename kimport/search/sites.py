"""Web sites where the user downloads the archive: they need an account, so kimport only opens
the right page. The archive is then found in the Downloads folder (``importing/watcher.py``)."""

from __future__ import annotations

import platform
import subprocess
import webbrowser
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote


class Site(NamedTuple):
    name: str
    address: str
    hint: str = "Download the KiCad files there"

    def url(self, text: str) -> str:
        return self.address.format(quote(text.strip(), safe=""))


SITES = (
    Site("SnapMagic", "https://www.snapeda.com/search/?q={}"),
    Site("Ultra Librarian", "https://app.ultralibrarian.com/search?queryText={}"),
    Site("SamacSys", "https://componentsearchengine.com/search?term={}"),
    Site("Mouser", "https://www.mouser.com/c/?q={}",
         "Open the product, then download its ECAD model"),
)


def is_web(address: str) -> bool:
    return address.lower().startswith(("https://", "http://"))


def open_page(address: str) -> bool:
    """Open a web page in the browser. For a file: show it in its folder. It is not opened
    itself, because a library would start KiCad."""
    if is_web(address):
        return webbrowser.open(address)
    path = Path(address)
    if not path.exists():
        return False
    if platform.system() == "Windows":
        subprocess.Popen(f'explorer /select,"{path}"')     # its own way to write the option
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])
    return True
