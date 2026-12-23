"""Questions asked to the user, with English buttons whatever the system language."""

from __future__ import annotations

import wx


def ask(parent, message: str, title: str, yes: str = "Yes", no: str = "No") -> bool:
    """Yes/no question with English labels (native buttons follow the Windows
    language). No is the default choice."""
    dlg = wx.MessageDialog(parent, message, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
    dlg.SetYesNoLabels(yes, no)
    try:
        return dlg.ShowModal() == wx.ID_YES
    finally:
        dlg.Destroy()
