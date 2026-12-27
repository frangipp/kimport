"""Menu of the "Sources" button: where the search by part number looks for components.

A tick switches a source on or off. The user can add folders that hold KiCad libraries, for
example the ones shared by a team. The menu reads the session and calls the window (set_source,
add_search_folder, remove_search_folder), which searches again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import wx

from kimport.app.session import Session
from kimport.search.found import EASYEDA, KICAD

if TYPE_CHECKING:
    from window.main_window import MainFrame


def _label(path: str) -> str:
    return path.replace("&", "&&")                 # "&" underlines a letter in a menu


def build(session: Session, window: "MainFrame") -> wx.Menu:
    cfg, menu = session.cfg, wx.Menu()

    def tick(text: str, on: bool, source: str = "") -> None:
        item = menu.AppendCheckItem(wx.ID_ANY, text)
        item.Check(on)
        item.Enable(bool(source))
        menu.Bind(wx.EVT_MENU, lambda e: window.set_source(source, not on), item)

    tick("Your libraries (see the Libraries step)", True)
    if session.finder.kicad.available:
        tick("KiCad libraries", cfg.kicad_search, KICAD)
    else:
        tick("KiCad libraries (not found on this computer)", False)
    tick("EasyEDA / LCSC (online: sends the part number to easyeda.com)", cfg.online_search,
         EASYEDA)
    menu.AppendSeparator()
    for folder, on in cfg.search_folders.items():
        tick(_label(folder), on, folder)
    menu.Bind(wx.EVT_MENU, lambda e: choose_folder(window),
              menu.Append(wx.ID_ANY, "Add a folder of libraries…"))
    if cfg.search_folders:
        remove = wx.Menu()
        for folder in cfg.search_folders:
            menu.Bind(wx.EVT_MENU, lambda e, f=folder: window.remove_search_folder(f),
                      remove.Append(wx.ID_ANY, _label(folder)))
        menu.AppendSubMenu(remove, "Remove from this list")
    return menu


def choose_folder(window: "MainFrame") -> None:
    with wx.DirDialog(window, "Folder that holds KiCad libraries (.kicad_sym, .pretty)",
                      style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST) as dialog:
        if dialog.ShowModal() == wx.ID_OK:
            window.add_search_folder(dialog.GetPath())
