"""Controls shared by the pages: banner, drop-down list, copyable text, log, folder field."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional, Sequence, Tuple

import wx
from wx.lib.wordwrap import wordwrap

from kimport.libraries.profile import display_path, expand_path
from window.controls.theme import Dark, dress


class Banner(wx.Panel):
    """Message at the top of the window, in place of a message box: the user can read it and
    go on working. A question has buttons; a click hides the banner, then runs the action.

    Only one message is on screen: the banner ``behind`` this one waits until it is closed."""

    def __init__(self, parent, behind: Optional["Banner"] = None):
        super().__init__(parent)
        self.behind = behind
        self.front: Optional[Banner] = None
        if behind is not None:
            behind.front = self
        self.open = False                      # has a message, maybe waiting
        self.text = ""
        self.buttons: list = []
        self.SetSizer(wx.BoxSizer(wx.HORIZONTAL))
        parent.Bind(wx.EVT_SIZE, self._on_parent_size)
        self.Hide()

    def show(self, text: str, actions: Sequence[Tuple[str, Optional[Callable]]] = (("OK", None),)
             ) -> None:
        self.text = text
        self.DestroyChildren()
        self.buttons = []
        sizer = self.GetSizer()
        sizer.Clear()
        self.label = wx.StaticText(self, label="")
        self.label.SetForegroundColour(Dark.FG)
        sizer.Add(self.label, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 8)
        sizer.AddStretchSpacer()               # the label keeps its size: nothing to redraw
        for label, action in actions:
            button = wx.Button(self, label=label)
            button.Bind(wx.EVT_BUTTON, lambda e, a=action: self._answer(a))
            self.buttons.append(button)
            sizer.Add(button, 0, wx.ALIGN_CENTER_VERTICAL | wx.TOP | wx.BOTTOM | wx.RIGHT, 6)
        self.SetBackgroundColour(Dark.BANNER)
        dress(self, Dark.BANNER)
        self.open = True
        self._place()

    def hide(self) -> None:
        if self.open:
            self.open = False
            self._place()

    def _covered(self) -> bool:
        return self.front is not None and (self.front.open or self.front._covered())

    def _place(self) -> None:
        """Show or hide this banner and those behind, in one drawing: otherwise Windows
        would move the page below together with the pixels of a banner drawn over it."""
        parent = self.GetParent()
        parent.Freeze()
        try:
            banner, hidden = self, self._covered()
            while banner is not None:
                banner.Show(banner.open and not hidden)
                if banner.IsShown():
                    banner._wrap()
                banner, hidden = banner.behind, hidden or banner.open
            parent.Layout()
        finally:
            parent.Thaw()

    def _answer(self, action: Optional[Callable]) -> None:
        self.hide()
        if action is not None:
            wx.CallAfter(action)               # the button must live until its event ends

    def _on_parent_size(self, evt) -> None:
        evt.Skip()
        if self and self.IsShown():
            self._wrap()
            self.GetParent().Layout()
            # Windows draws last, once the mouse rests: the text would be missing until then.
            self.Update()
            self.label.Update()

    def _wrap(self) -> None:
        """Lines as long as the room left by the buttons. The label only changes when a line
        breaks somewhere else: written again at each step, it would blink while the window is
        resized."""
        room = (self.GetParent().GetClientSize().width
                - sum(b.GetBestSize().width + 6 for b in self.buttons) - self.FromDIP(46))
        text = wordwrap(self.text, max(self.FromDIP(200), room), wx.ClientDC(self.label))
        if text != self.label.GetLabelText():
            self.label.SetLabelText(text)
            self.InvalidateBestSize()


class ScrolledPage(wx.ScrolledWindow):
    """Page that scrolls when the window is too small for it, and stays still on a click.

    wx shows in full the frame around the control that receives the keyboard. The page then
    moved when a button was pressed: the button was no longer under the mouse, and the click
    was lost. Only a hidden control reached with the keyboard moves the page."""

    def __init__(self, parent, style: int = wx.VSCROLL):
        super().__init__(parent, style=style)
        self.SetScrollRate(0, self.FromDIP(12))

    def ShouldScrollToChildOnFocus(self, child) -> bool:  # noqa: N802
        rect = child.GetScreenRect()
        view = wx.Rect(self.ClientToScreen(wx.Point(0, 0)), self.GetClientSize())
        return not view.Contains(rect) and not rect.Contains(wx.GetMousePosition())


def readable_size(size: int) -> str:
    if size >= 1e9:
        return f"{size / 1e9:.1f} GB"
    return f"{size / 1e6:.1f} MB" if size >= 1e5 else f"{max(1, round(size / 1e3))} kB"


class DropDown(wx.Button):
    """Choice list that looks like the "Add to a library" menu: a button opening a
    native menu (dark and readable on hover, unlike the wx.Choice list). Same
    interface as wx.Choice for the parts we use, and emits ``wx.EVT_CHOICE``.

    Windows reserves a column for check marks on the left of menus: here it
    ticks the selected item."""

    ARROW = " ▾"  # like "Add to a library ▾"

    def __init__(self, parent, choices=()):
        super().__init__(parent)  # centred text, like the other buttons
        self._items: list = list(choices)
        self._sel = wx.NOT_FOUND
        self.notes: dict = {}      # item -> text added after it in the menu
        self.Bind(wx.EVT_BUTTON, self._popup)
        self._update()

    # --- wx.Choice interface
    def GetCount(self) -> int:  # noqa: N802
        return len(self._items)

    def GetString(self, i: int) -> str:  # noqa: N802
        return self._items[i]

    def GetStrings(self) -> list:  # noqa: N802
        return list(self._items)

    def SetString(self, i: int, text: str) -> None:  # noqa: N802
        self._items[i] = text
        self._update()

    def Set(self, items) -> None:  # noqa: N802
        self._items, self._sel = list(items), wx.NOT_FOUND
        self._update()

    SetItems = Set

    def Append(self, text: str) -> int:  # noqa: N802
        self._items.append(text)
        self._update()
        return len(self._items) - 1

    def Delete(self, i: int) -> None:  # noqa: N802
        del self._items[i]
        if self._sel == i:
            self._sel = wx.NOT_FOUND
        elif self._sel > i:
            self._sel -= 1
        self._update()

    def GetSelection(self) -> int:  # noqa: N802
        return self._sel

    def SetSelection(self, i: int) -> None:  # noqa: N802
        self._sel = i if 0 <= i < len(self._items) else wx.NOT_FOUND
        self._update()

    def GetStringSelection(self) -> str:  # noqa: N802
        return self._items[self._sel] if self._sel != wx.NOT_FOUND else ""

    def SetStringSelection(self, text: str) -> bool:  # noqa: N802
        if text not in self._items:
            return False
        self.SetSelection(self._items.index(text))
        return True

    # --- internal
    def _update(self) -> None:
        self.SetLabel(self.GetStringSelection() + self.ARROW)
        # Fixed width, that of the longest item, so that the button keeps its size
        # from one selection to the next.
        widest = max((self.GetTextExtent(t + self.ARROW).width for t in self._items),
                     default=self.FromDIP(60))
        self.SetMinSize((widest + self.FromDIP(24), -1))
        if self.GetContainingSizer():
            self.GetParent().Layout()

    def _popup(self, _evt) -> None:
        menu = wx.Menu()
        for i, text in enumerate(self._items):
            note = self.notes.get(text)
            item = menu.AppendCheckItem(wx.ID_ANY, f"{text}   ({note})" if note else text)
            item.Check(i == self._sel)
            menu.Bind(wx.EVT_MENU, lambda e, i=i: self._pick(i), item)
        self.PopupMenu(menu, (0, self.GetSize().height))
        menu.Destroy()

    def _pick(self, i: int) -> None:
        if i == self._sel:
            return
        self.SetSelection(i)
        evt = wx.CommandEvent(wx.wxEVT_CHOICE, self.GetId())
        evt.SetEventObject(self)
        evt.SetInt(i)
        evt.SetString(self._items[i])
        self.GetEventHandler().ProcessEvent(evt)


class CopyableText(wx.TextCtrl):
    """Line of information that can be selected and copied (unlike
    wx.StaticText): read-only field, no border, background colour. One line only:
    its height is the control's native one, so text is never cut off (see
    CopyableLines)."""

    LOOKS_LIKE_LABEL = True   # coloured like its parent by theme.apply_theme

    def __init__(self, parent, text: str = "", mono: bool = False):
        super().__init__(parent, value=text, style=wx.TE_READONLY | wx.BORDER_NONE)
        self.SetBackgroundColour(parent.GetBackgroundColour())
        if mono:
            self.SetFont(wx.Font(wx.FontInfo(self.GetFont().GetPointSize())
                                 .Family(wx.FONTFAMILY_TELETYPE)))
        # A long text must not widen the window (it can still be copied in full).
        self.SetMinSize((self.FromDIP(120), -1))

    def set(self, text: str) -> None:
        self.ChangeValue(text)
        self.SetToolTip(text)


class CopyableLines(wx.BoxSizer):
    """Several copyable lines, one field per line (at most ``count``: extra lines
    are merged into the last one). With ``fit``, unused lines are hidden
    (remember to lay out the parent again)."""

    def __init__(self, parent, count: int, text: str = "", mono: bool = False,
                 fit: bool = False):
        super().__init__(wx.VERTICAL)
        self.fit = fit
        self.lines = [CopyableText(parent, mono=mono) for _ in range(count)]
        for line in self.lines:
            self.Add(line, 0, wx.EXPAND)
        self.set(text)

    def set(self, text: str) -> None:
        parts = text.split("\n")
        n = len(self.lines)
        if len(parts) > n:
            parts = parts[:n - 1] + ["   ".join(parts[n - 1:])]
        for i, (line, part) in enumerate(zip(self.lines, parts + [""] * n)):
            line.set(part)
            if self.fit:
                self.Show(line, i < len(parts))

    def GetValue(self) -> str:
        return "\n".join(line.GetValue() for line in self.lines).rstrip("\n")


def line_colour(line: str) -> wx.Colour:
    """Colour of a report line, from its shape."""
    s = line.lstrip()
    if line.startswith("  ✗ "):        # pins and pads that do not match
        return Dark.ALERT
    if s.startswith(("✗", "Error", "Unreadable")) or " failed" in s or s.startswith("Cannot"):
        return Dark.ERROR
    if s.startswith(("!", "⚠")) or line.startswith("  - "):
        return Dark.WARN
    if line.startswith("  + ") or s.startswith("Settings saved") or " imported into " in s \
            or " restored into " in s:
        return Dark.OK
    if line.startswith("  = ") or s.startswith(("Version ", "In KiCad,")):
        return Dark.MUTED
    return Dark.FG


class LogView(wx.TextCtrl):
    """Read-only report area: each line takes the colour of its type of
    information (success, warning, error, detail)."""

    def __init__(self, parent):
        super().__init__(parent, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2
                         | wx.HSCROLL)
        self.SetFont(wx.Font(wx.FontInfo(9).Family(wx.FONTFAMILY_TELETYPE)))

    def SetValue(self, text: str) -> None:  # noqa: N802 - wx API
        self.Freeze()
        try:
            self.Clear()
            for line in text.split("\n"):
                self.SetDefaultStyle(wx.TextAttr(line_colour(line)))
                self.AppendText(line + "\n")
            self.SetInsertionPoint(0)
            self.ShowPosition(0)
        finally:
            self.Thaw()


class PathPicker(wx.BoxSizer):
    """Folder: field + "Browse…" button. The path is shown relative to the project
    (``${KIPRJMOD}/…``) when ``project`` is given; the value stays absolute
    (GetPath). ``on_done``: the user has finished to type the path, or has chosen a folder."""

    def __init__(self, parent, project: Optional[Callable[[], str]] = None,
                 on_change: Optional[Callable[[], None]] = None,
                 on_done: Optional[Callable[[], None]] = None):
        super().__init__(wx.HORIZONTAL)
        self.parent, self.project, self.on_change = parent, project, on_change
        self._abs = ""
        self.on_done = on_done or (lambda: None)
        self.text = wx.TextCtrl(parent, style=wx.TE_PROCESS_ENTER if on_done else 0)
        self.text.Bind(wx.EVT_TEXT, self._edited)
        if on_done:
            self.text.Bind(wx.EVT_TEXT_ENTER, lambda e: on_done())
            self.text.Bind(wx.EVT_KILL_FOCUS, self._left)
        browse = wx.Button(parent, label="Browse…")
        browse.Bind(wx.EVT_BUTTON, self._browse)
        self.Add(self.text, 1, wx.EXPAND | wx.RIGHT, 6)
        self.Add(browse, 0)

    def _project(self) -> Optional[Path]:
        p = self.project() if self.project else ""
        return Path(p) if p else None

    def GetPath(self) -> str:  # noqa: N802
        return self._abs

    def SetPath(self, path: str) -> None:  # noqa: N802
        self._abs = str(Path(path)) if path else ""
        self.refresh()

    def refresh(self) -> None:
        """Show the path again (after the project folder changed)."""
        shown = display_path(self._abs, self._project()) if self.project else self._abs
        self.text.ChangeValue(shown if self._abs else "")
        if self.on_change:
            self.on_change()

    def _edited(self, _):
        text = self.text.GetValue().strip()
        self._abs = expand_path(text, self._project()) if text else ""
        if self.on_change:
            self.on_change()

    def _browse(self, _):
        with wx.DirDialog(self.parent, "Choose a folder", defaultPath=self._abs,
                          style=wx.DD_DEFAULT_STYLE) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.SetPath(dlg.GetPath())
                self.on_done()

    def _left(self, evt) -> None:
        evt.Skip()
        if not self.text.IsBeingDeleted():
            self.on_done()
