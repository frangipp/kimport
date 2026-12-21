"""Shared UI parts: copyable text, icons, window sizes, dark theme, sharp
rendering on Windows."""

from __future__ import annotations

import platform
import traceback
from pathlib import Path
from typing import Callable, Optional

import wx

from kimport.profile import display_path, expand_path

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
        "To review": wx.Colour(30, 72, 88),
        "Analyzing…": wx.Colour(66, 54, 96),
        "Importing…": wx.Colour(66, 54, 96),
        "Preparing…": wx.Colour(66, 54, 96),
    }
    ACCENT = wx.Colour(58, 112, 180)     # current step, main buttons
    STEP = wx.Colour(58, 58, 64)         # other steps
    STEP_HOVER = wx.Colour(72, 72, 80)
    # Text of a part in the review tree, by change.
    CHANGES = {
        "add": wx.Colour(125, 195, 140),
        "rename": wx.Colour(125, 195, 140),
        "replace": wx.Colour(225, 165, 85),
        "replaced": wx.Colour(225, 165, 85),
        "conflict": wx.Colour(240, 200, 80),
        "remove": wx.Colour(230, 125, 115),
        "in use": wx.Colour(150, 150, 158),
        "keep": wx.Colour(150, 150, 158),
        "identical": wx.Colour(150, 150, 158),
        "unchanged": wx.Colour(225, 225, 228),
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


THEME = {"native": False}


def set_enabled(win: wx.Window, on: bool) -> None:
    """Enable or grey out a control. With the fallback theme (colours set by
    hand), the text of a disabled button would keep its colour: it is dimmed."""
    win.Enable(on)
    if not THEME["native"] and isinstance(win, wx.Button):
        win.SetForegroundColour(Dark.FG if on else wx.Colour(105, 105, 112))
        win.Refresh()


def apply_theme(win: wx.Window, native: bool) -> None:
    """Dark colours on a window and its children. In native dark mode only the
    copyable texts (which mimic a label) are recoloured."""
    THEME["native"] = native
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
        elif isinstance(child, wx.Button):
            child.SetBackgroundColour(Dark.BG)
            set_enabled(child, child.IsEnabled())
        elif isinstance(child, (wx.TextCtrl, wx.ListCtrl, wx.TreeCtrl, wx.Choice, wx.ComboBox)):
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


# =================================================================== single window parts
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


class StepBar(wx.Panel):
    """The band at the top of the window: the steps of the tool, in order, drawn
    as arrows. Every step can be clicked; ``on_select(index)`` is called."""

    def __init__(self, parent, steps, on_select: Callable[[int], None]):
        super().__init__(parent, style=wx.WANTS_CHARS)
        self.steps = list(steps)
        self.badges = [""] * len(self.steps)
        self.muted = [False] * len(self.steps)
        self.current = 0
        self.hover = -1
        self.on_select = on_select
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetMinSize((-1, self.FromDIP(38)))
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: self.Refresh())
        self.Bind(wx.EVT_MOTION, self._motion)
        self.Bind(wx.EVT_LEAVE_WINDOW, lambda e: self._set_hover(-1))
        self.Bind(wx.EVT_LEFT_DOWN, self._click)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))

    def select(self, i: int) -> None:
        self.current = i
        self.Refresh()

    def set_badge(self, i: int, text: str) -> None:
        if self.badges[i] != text:
            self.badges[i] = text
            self.Refresh()

    def _rects(self):
        w, h = self.GetClientSize()
        n = len(self.steps)
        step = w / n
        return [(int(i * step), 0, int((i + 1) * step) - int(i * step), h) for i in range(n)]

    def _hit(self, x: int) -> int:
        for i, (rx, _, rw, _) in enumerate(self._rects()):
            if rx <= x < rx + rw:
                return i
        return -1

    def _set_hover(self, i: int) -> None:
        if i != self.hover:
            self.hover = i
            self.Refresh()

    def _motion(self, evt):
        self._set_hover(self._hit(evt.GetX()))

    def _click(self, evt):
        i = self._hit(evt.GetX())
        if i >= 0:
            self.on_select(i)

    def _paint(self, _):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(self.GetParent().GetBackgroundColour()))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        tip = self.FromDIP(12)
        font = self.GetFont()
        bold = font.Bold()
        for i, (x, y, w, h) in enumerate(self._rects()):
            colour = Dark.ACCENT if i == self.current else (
                Dark.STEP_HOVER if i == self.hover else Dark.STEP)
            path = gc.CreatePath()
            left_notch = tip if i > 0 else 0
            right_tip = tip if i < len(self.steps) - 1 else 0
            gap = self.FromDIP(3)
            path.MoveToPoint(x, y)
            path.AddLineToPoint(x + w - right_tip - gap, y)
            path.AddLineToPoint(x + w - gap, y + h / 2)
            path.AddLineToPoint(x + w - right_tip - gap, y + h)
            path.AddLineToPoint(x, y + h)
            path.AddLineToPoint(x + left_notch, y + h / 2)
            path.CloseSubpath()
            gc.SetBrush(wx.Brush(colour))
            gc.SetPen(wx.TRANSPARENT_PEN)
            gc.FillPath(path)
            text = f"{i + 1}  {self.steps[i]}"
            fg = Dark.MUTED if self.muted[i] and i != self.current else Dark.FG
            gc.SetFont(bold if i == self.current else font, fg)
            tw, th = gc.GetTextExtent(text)[:2]
            badge = self.badges[i]
            bw = 0
            if badge:
                bw = gc.GetTextExtent(badge)[0] + self.FromDIP(12)
            tx = x + left_notch + (w - left_notch - right_tip - gap - tw - bw) / 2
            gc.DrawText(text, tx, y + (h - th) / 2)
            if badge:
                bx, bh = tx + tw + self.FromDIP(8), th + self.FromDIP(4)
                warn = badge.startswith("⚠")
                gc.SetBrush(wx.Brush(Dark.WARN if warn else wx.Colour(235, 235, 240)))
                gc.DrawRoundedRectangle(bx, y + (h - bh) / 2, bw - self.FromDIP(4), bh, bh / 2)
                gc.SetFont(font, wx.Colour(30, 30, 32))
                gc.DrawText(badge, bx + self.FromDIP(4), y + (h - th) / 2)


class DropZone(wx.Panel):
    """Dashed area that receives dropped files and opens a file dialog when
    clicked. ``on_files(paths)`` receives the chosen paths."""

    TEXT = ("Drop .zip archives or component folders here, or click to choose archives")

    def __init__(self, parent, on_files: Callable[[list], None]):
        super().__init__(parent)
        self.on_files = on_files
        self.hover = False
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetMinSize((-1, self.FromDIP(54)))
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self.SetToolTip("Click to choose .zip archives, or drag archives and folders "
                        "from the file explorer")
        self.SetDropTarget(PathDrop(on_files))
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: self.Refresh())
        self.Bind(wx.EVT_ENTER_WINDOW, lambda e: self._set_hover(True))
        self.Bind(wx.EVT_LEAVE_WINDOW, lambda e: self._set_hover(False))
        self.Bind(wx.EVT_LEFT_UP, self._browse)

    def _set_hover(self, on: bool) -> None:
        self.hover = on
        self.Refresh()

    def _browse(self, _):
        with wx.FileDialog(self, "Choose archives", wildcard="Zip archives (*.zip)|*.zip",
                           style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.on_files([Path(p) for p in dlg.GetPaths()])

    def _paint(self, _):
        dc = wx.AutoBufferedPaintDC(self)
        bg = self.GetParent().GetBackgroundColour()
        dc.SetBackground(wx.Brush(bg))
        dc.Clear()
        w, h = self.GetClientSize()
        m = self.FromDIP(2)
        colour = Dark.ACCENT if self.hover else Dark.MUTED
        fill = wx.Colour(40, 52, 68) if self.hover else Dark.INPUT
        dc.SetBrush(wx.Brush(fill))
        dc.SetPen(wx.Pen(colour, self.FromDIP(1), wx.PENSTYLE_SHORT_DASH))
        dc.DrawRoundedRectangle(m, m, w - 2 * m, h - 2 * m, self.FromDIP(6))
        dc.SetTextForeground(Dark.FG if self.hover else Dark.MUTED)
        dc.SetFont(self.GetFont())
        text = "⇩  " + self.TEXT
        tw, th = dc.GetTextExtent(text)
        dc.DrawText(text, max(m * 4, (w - tw) // 2), (h - th) // 2)


class PathDrop(wx.FileDropTarget):
    def __init__(self, on_files: Callable[[list], None]):
        super().__init__()
        self.on_files = on_files

    def OnDropFiles(self, x, y, filenames):  # noqa: N802 - wx API
        self.on_files([Path(f) for f in filenames])
        return True


class SvgView(wx.Panel):
    """Small drawing (SVG) on a light card, with a caption under it."""

    def __init__(self, parent, caption: str, size=(170, 120), card=wx.Colour(236, 236, 232)):
        super().__init__(parent)
        self.caption = caption
        self.card = card
        self.svg = None
        self.message = ""
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetMinSize(self.FromDIP(wx.Size(*size)))
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: self.Refresh())

    def set_svg(self, data: Optional[bytes], message: str = "") -> None:
        self.svg = None
        if data:
            try:
                import wx.svg
                self.svg = wx.svg.SVGimage.CreateFromBytes(data)
            except Exception:  # noqa: BLE001 - unreadable drawing: show the message
                self.svg = None
                message = message or "cannot display the drawing"
        self.message = message
        self.Refresh()

    def _paint(self, _):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(self.GetParent().GetBackgroundColour()))
        dc.Clear()
        w, h = self.GetClientSize()
        cap_h = dc.GetTextExtent("Ag")[1] + self.FromDIP(4)
        card_h = h - cap_h
        dc.SetPen(wx.Pen(Dark.STEP))
        dc.SetBrush(wx.Brush(self.card if self.svg else Dark.INPUT))
        dc.DrawRoundedRectangle(0, 0, w, card_h, self.FromDIP(4))
        if self.svg is not None and self.svg.width > 0 and self.svg.height > 0:
            pad = self.FromDIP(8)
            scale = min((w - 2 * pad) / self.svg.width, (card_h - 2 * pad) / self.svg.height)
            bw, bh = max(1, int(self.svg.width * scale)), max(1, int(self.svg.height * scale))
            bmp = self.svg.ConvertToScaledBitmap(wx.Size(bw, bh), self)
            dc.DrawBitmap(bmp, (w - bw) // 2, (card_h - bh) // 2, True)
        elif self.message:
            dc.SetTextForeground(Dark.MUTED)
            dc.SetFont(self.GetFont().Smaller())
            tw, th = dc.GetTextExtent(self.message)
            dc.DrawText(self.message, max(2, (w - tw) // 2), (card_h - th) // 2)
        dc.SetTextForeground(Dark.MUTED)
        dc.SetFont(self.GetFont().Smaller())
        tw, _ = dc.GetTextExtent(self.caption)
        dc.DrawText(self.caption, (w - tw) // 2, card_h + self.FromDIP(2))


def tree_icons(win: wx.Window) -> wx.ImageList:
    """Small glyphs of the review tree, in this order: component imported with
    kimport, component added outside kimport, staged import, symbol, footprint,
    3D model."""
    size = win.FromDIP(16)
    images = wx.ImageList(size, size)

    def draw(paint) -> None:
        bmp = wx.Bitmap(size, size, 32)
        bmp.UseAlpha()
        dc = wx.MemoryDC(bmp)
        dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0)))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        paint(gc, size)
        del gc
        dc.SelectObject(wx.NullBitmap)
        images.Add(bmp)

    def kimport_logo(gc, s):
        icon = ICONS / "kimport-24.png"
        if icon.is_file():
            img = wx.Image(str(icon), wx.BITMAP_TYPE_PNG).Scale(s, s, wx.IMAGE_QUALITY_HIGH)
            gc.DrawBitmap(wx.Bitmap(img), 0, 0, s, s)
        else:
            gc.SetBrush(wx.Brush(Dark.ACCENT))
            gc.DrawEllipse(2, 2, s - 4, s - 4)

    def manual(gc, s):  # discreet hollow circle
        gc.SetPen(wx.Pen(Dark.MUTED, max(1, s // 10)))
        gc.SetBrush(wx.TRANSPARENT_BRUSH)
        gc.DrawEllipse(s * 0.25, s * 0.25, s * 0.5, s * 0.5)

    def staged(gc, s):  # plus in a blue disc
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.SetBrush(wx.Brush(Dark.ACCENT))
        gc.DrawEllipse(1, 1, s - 2, s - 2)
        gc.SetPen(wx.Pen(wx.WHITE, max(2, s // 8)))
        gc.StrokeLine(s / 2, s * 0.27, s / 2, s * 0.73)
        gc.StrokeLine(s * 0.27, s / 2, s * 0.73, s / 2)

    def symbol(gc, s):  # amplifier triangle with two pins
        gc.SetPen(wx.Pen(wx.Colour(200, 120, 110), max(1, s // 12)))
        gc.SetBrush(wx.Brush(wx.Colour(250, 240, 200)))
        p = gc.CreatePath()
        p.MoveToPoint(s * 0.3, s * 0.15)
        p.AddLineToPoint(s * 0.85, s * 0.5)
        p.AddLineToPoint(s * 0.3, s * 0.85)
        p.CloseSubpath()
        gc.DrawPath(p)
        gc.StrokeLine(s * 0.05, s * 0.35, s * 0.3, s * 0.35)
        gc.StrokeLine(s * 0.05, s * 0.65, s * 0.3, s * 0.65)

    def footprint(gc, s):  # outline with four pads
        gc.SetPen(wx.Pen(wx.Colour(220, 220, 120), max(1, s // 14)))
        gc.SetBrush(wx.TRANSPARENT_BRUSH)
        gc.DrawRectangle(s * 0.22, s * 0.22, s * 0.56, s * 0.56)
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.SetBrush(wx.Brush(wx.Colour(200, 60, 60)))
        for x in (0.05, 0.75):
            for y in (0.25, 0.6):
                gc.DrawRectangle(s * x, s * y, s * 0.2, s * 0.15)

    def model(gc, s):  # cube
        gc.SetPen(wx.Pen(wx.Colour(120, 170, 220), max(1, s // 14)))
        top = gc.CreatePath()
        top.MoveToPoint(s * 0.5, s * 0.1)
        top.AddLineToPoint(s * 0.9, s * 0.3)
        top.AddLineToPoint(s * 0.5, s * 0.5)
        top.AddLineToPoint(s * 0.1, s * 0.3)
        top.CloseSubpath()
        gc.SetBrush(wx.Brush(wx.Colour(150, 195, 235)))
        gc.DrawPath(top)
        for pts, colour in ((((0.1, 0.3), (0.5, 0.5), (0.5, 0.9), (0.1, 0.7)), (90, 140, 200)),
                            (((0.9, 0.3), (0.5, 0.5), (0.5, 0.9), (0.9, 0.7)), (60, 105, 165))):
            side = gc.CreatePath()
            side.MoveToPoint(s * pts[0][0], s * pts[0][1])
            for x, y in pts[1:]:
                side.AddLineToPoint(s * x, s * y)
            side.CloseSubpath()
            gc.SetBrush(wx.Brush(wx.Colour(*colour)))
            gc.DrawPath(side)

    for paint in (kimport_logo, manual, staged, symbol, footprint, model):
        draw(paint)
    return images
