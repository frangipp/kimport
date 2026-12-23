"""Web sites where the user downloads the archive: they need an account, so kimport only opens
the right page. The archive is then found in the Downloads folder (``importing/watcher.py``)."""

from __future__ import annotations

import webbrowser
from typing import NamedTuple
from urllib.parse import quote


class Site(NamedTuple):
    name: str
    address: str

    def url(self, text: str) -> str:
        return self.address.format(quote(text.strip(), safe=""))


SITES = (
    Site("SnapMagic", "https://www.snapeda.com/search/?q={}"),
    Site("Ultra Librarian", "https://app.ultralibrarian.com/search?queryText={}"),
    Site("SamacSys", "https://componentsearchengine.com/search?term={}"),
)


def open_page(url: str) -> bool:
    return webbrowser.open(url)
