"""Questions asked to the user, with English buttons whatever the system language."""

from __future__ import annotations

import wx

RELOAD_NOTE = (
    "KiCad 10 only reads the project library tables when the project is opened "
    "(there is no API to reload them yet).\n\n"
    "Close and reopen the project in KiCad to see the libraries.\n\n"
    "Until then, do not confirm \"Manage Libraries\": KiCad would rewrite the tables "
    "with its old list and erase the new entries.")


def ask(parent, message: str, title: str, yes: str = "Yes", no: str = "No") -> bool:
    """Yes/no question with English labels (native buttons follow the Windows
    language). No is the default choice."""
    dlg = wx.MessageDialog(parent, message, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
    dlg.SetYesNoLabels(yes, no)
    try:
        return dlg.ShowModal() == wx.ID_YES
    finally:
        dlg.Destroy()


def ask_save(parent, message: str, title: str) -> int:
    """Save / Discard / Cancel. Returns wx.ID_YES (save), wx.ID_NO (discard) or
    wx.ID_CANCEL. Cancel is the default."""
    dlg = wx.MessageDialog(parent, message, title,
                           wx.YES_NO | wx.CANCEL | wx.CANCEL_DEFAULT | wx.ICON_QUESTION)
    dlg.SetYesNoCancelLabels("Save", "Discard", "Cancel")
    try:
        return dlg.ShowModal()
    finally:
        dlg.Destroy()
