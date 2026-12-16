"""Shared UI parts: copyable text, icons, window sizes, dark theme, sharp
rendering on Windows."""

from __future__ import annotations

import platform
import traceback
from pathlib import Path
from typing import Callable, Optional

import wx

from kimport.library import display_path, expand_path

APP_ID = "io.github.kimport.importer"
ICONS = Path(__file__).resolve().parent / "icons"


# =================================================================== Windows
def prepare_process() -> None:
    """Call before creating wx.App.

    * Declares the process "DPI aware": without it, Windows scales the window up
      like a picture on a 125 % or 150 % screen, and all the text (Browse dialogs
      included) is blurred.
    * Gives the application its own identifier, so that the taskbar shows the
      window's icon and not python.exe's.
    """
    if platform.system() != "Windows":
        return
    import ctypes
    try:  # Windows 10 1703+: per monitor, v2
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


# =================================================================== dark theme
class Dark:
    BG = wx.Colour(43, 43, 46)        # windows
    INPUT = wx.Colour(30, 30, 32)     # fields, lists
    FG = wx.Colour(225, 225, 228)
    MUTED = wx.Colour(150, 150, 158)
    # Message text, by type of information (subtle).
    OK = wx.Colour(125, 195, 140)
    WARN = wx.Colour(215, 180, 100)
    ERROR = wx.Colour(230, 125, 115)
    # Row background in the list, by state.
    ROWS = {
        "Ready": wx.Colour(36, 56, 84),
        "Conflict": wx.Colour(92, 70, 26),
        "Imported": wx.Colour(34, 70, 44),
        "Removed": wx.Colour(58, 58, 62),
        "Error": wx.Colour(98, 38, 38),
        "Analyzing…": wx.Colour(66, 54, 96),
        "Importing…": wx.Colour(66, 54, 96),
    }


def enable_dark_mode(app: wx.App) -> bool:
    """Native dark mode on Windows (wxWidgets 3.3, shipped with KiCad 10).
    Returns False if unavailable: apply_theme() takes over."""
    if platform.system() != "Windows" or not hasattr(app, "MSWEnableDarkMode"):
        return False
    try:
        return bool(app.MSWEnableDarkMode(getattr(wx.PyApp, "DarkMode_Always", 1)))
    except Exception:
        return False


def apply_theme(win: wx.Window, native: bool) -> None:
    """Dark colours on a window and its children. In native dark mode only the
    copyable texts (which mimic a label) are recoloured."""
    for child in [win] + list(_descendants(win)):
        if isinstance(child, CopyableText):
            child.SetBackgroundColour(child.GetParent().GetBackgroundColour())
            if not native:
                child.SetForegroundColour(Dark.FG)
        elif isinstance(child, (wx.Choice, wx.ComboBox)):
            # The drop-down list stays light in native dark mode: white text on a white
            # background. So the colours are always set explicitly.
            child.SetBackgroundColour(Dark.INPUT)
            child.SetForegroundColour(Dark.FG)
        elif native:
            continue
        elif isinstance(child, (wx.TextCtrl, wx.ListCtrl, wx.Choice, wx.ComboBox)):
            child.SetBackgroundColour(Dark.INPUT)
            child.SetForegroundColour(Dark.FG)
        else:
            child.SetBackgroundColour(Dark.BG)
            child.SetForegroundColour(Dark.FG)
    if not native:  # CopyableText took its parent's colour before the parent changed
        for child in _descendants(win):
            if isinstance(child, CopyableText):
                child.SetBackgroundColour(child.GetParent().GetBackgroundColour())
    win.Refresh()


def _descendants(win: wx.Window):
    for c in win.GetChildren():
        yield c
        yield from _descendants(c)


# =================================================================== drop-downs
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
            item = menu.AppendCheckItem(wx.ID_ANY, text)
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


# =================================================================== copyable text
class CopyableText(wx.TextCtrl):
    """Line of information that can be selected and copied (unlike
    wx.StaticText): read-only field, no border, background colour. One line only:
    its height is the control's native one, so text is never cut off (see
    CopyableLines)."""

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


# =================================================================== coloured messages
def line_colour(line: str) -> wx.Colour:
    """Colour of a report line, from its shape."""
    s = line.lstrip()
    if s.startswith(("✗", "Error", "Unreadable")) or " failed" in s or s.startswith("Cannot"):
        return Dark.ERROR
    if s.startswith(("!", "⚠")) or line.startswith("  - "):
        return Dark.WARN
    if line.startswith("  + ") or s.startswith("Settings saved") or " imported into " in s:
        return Dark.OK
    if line.startswith("  = ") or s.startswith(("Backup:", "In KiCad,")):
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


# =================================================================== paths
class PathPicker(wx.BoxSizer):
    """Folder: field + "Browse…" button. The path is shown relative to the project
    (``${KIPRJMOD}/…``) when ``project`` is given; the value stays absolute
    (GetPath)."""

    def __init__(self, parent, project: Optional[Callable[[], str]] = None,
                 on_change: Optional[Callable[[], None]] = None):
        super().__init__(wx.HORIZONTAL)
        self.parent, self.project, self.on_change = parent, project, on_change
        self._abs = ""
        self.text = wx.TextCtrl(parent)
        self.text.Bind(wx.EVT_TEXT, self._edited)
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


def ask(parent, message: str, title: str, yes: str = "Yes", no: str = "No") -> bool:
    """Yes/no question with English labels (native buttons follow the Windows
    language). No is the default choice."""
    dlg = wx.MessageDialog(parent, message, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
    dlg.SetYesNoLabels(yes, no)
    try:
        return dlg.ShowModal() == wx.ID_YES
    finally:
        dlg.Destroy()


def ok_cancel_buttons(parent) -> wx.StdDialogButtonSizer:
    """OK / Cancel with English labels whatever the system language."""
    sizer = wx.StdDialogButtonSizer()
    sizer.AddButton(wx.Button(parent, wx.ID_OK, "OK"))
    sizer.AddButton(wx.Button(parent, wx.ID_CANCEL, "Cancel"))
    sizer.Realize()
    return sizer


# =================================================================== windows
def app_icons() -> wx.IconBundle:
    """Window icons (title bar, taskbar): those of the plugin."""
    bundle = wx.IconBundle()
    sources = {16: "kimport-24.png", 24: "kimport-24.png", 32: "kimport-48.png",
               48: "kimport-48.png"}
    for size, name in sources.items():
        path = ICONS / name
        if path.is_file():
            img = wx.Image(str(path), wx.BITMAP_TYPE_PNG)
            if img.IsOk():
                if img.GetWidth() != size:
                    img = img.Scale(size, size, wx.IMAGE_QUALITY_HIGH)
                bundle.AddIcon(wx.Icon(wx.Bitmap(img)))
    return bundle


def fit_on_screen(win: wx.TopLevelWindow, width: int = 0, height: int = 0,
                  min_height: Optional[int] = None, grow: float = 1.0) -> None:
    """Initial size (``width``/``height`` in pixels independent of the Windows
    scaling, 0 = best size), limited to the screen. The minimum size is the room
    the controls need, so that they never overlap (``min_height`` for a window
    whose content scrolls). ``grow`` scales the default height (1.25 = 25 % more
    than the best size)."""
    best = win.GetBestSize()
    area = wx.Display(max(0, wx.Display.GetFromWindow(win))).GetClientArea()
    w = min(max(win.FromDIP(width), best.width), int(area.width * 0.95))
    h = min(max(win.FromDIP(height), int(best.height * grow)), int(area.height * 0.9))
    mh = best.height if min_height is None else win.FromDIP(min_height)
    win.SetMinSize((min(best.width, w), min(mh, h)))
    win.SetSize((w, h))
    win.Layout()
    win.CentreOnScreen()


def show_error(parent, title: str, exc: BaseException) -> None:
    wx.MessageBox(f"{exc}\n\n{traceback.format_exc(limit=3)}", title,
                  wx.OK | wx.ICON_ERROR, parent)


RELOAD_NOTE = (
    "KiCad 10 only reads the project library tables when the project is opened "
    "(there is no API to reload them yet).\n\n"
    "Close and reopen the project in KiCad to see the libraries.\n\n"
    "Until then, do not confirm \"Manage Libraries\": KiCad would rewrite the tables "
    "with its old list and erase the new entries.")
