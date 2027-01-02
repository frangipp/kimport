"""Look of the window: colours, dark mode, sharp text on Windows, icon, size."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

import wx

APP_ID = "io.github.kimport.importer"
ICONS = Path(__file__).resolve().parents[2] / "icons"


def prepare_process() -> None:
    """Call before creating wx.App.

    * Declares the process "DPI aware": without it, Windows scales the window up
      like a picture on a 125 % or 150 % screen, and all the text (Browse dialogs
      included) is blurred.
    * Gives the application its own identifier, so that the taskbar shows the
      window's icon and not python.exe's.
    * Lets the window interrupt the background threads ten times more often: by default,
      each call to wx waits up to 5 ms while another thread computes.
    """
    sys.setswitchinterval(0.0005)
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


class Dark:
    BG = wx.Colour(43, 43, 46)        # windows
    INPUT = wx.Colour(30, 30, 32)     # fields, lists
    FG = wx.Colour(225, 225, 228)
    MUTED = wx.Colour(150, 150, 158)
    DISABLED = wx.Colour(105, 105, 112)
    # Message text, by type of information (subtle).
    OK = wx.Colour(125, 195, 140)
    WARN = wx.Colour(215, 180, 100)
    ERROR = wx.Colour(230, 125, 115)
    ALERT = wx.Colour(255, 85, 75)       # not subtle: the footprint cannot be trusted
    # Row background in the list, by state.
    ROWS = {
        "Ready": wx.Colour(36, 56, 84),
        "Imported": wx.Colour(34, 70, 44),
        "Removed": wx.Colour(58, 58, 62),
        "Error": wx.Colour(98, 38, 38),
        "To review": wx.Colour(30, 72, 88),
        "Analyzing…": wx.Colour(66, 54, 96),
        "Preparing…": wx.Colour(66, 54, 96),
    }
    BANNER = wx.Colour(74, 60, 30)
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
        "missing": wx.Colour(215, 180, 100),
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
    hand), the text of a disabled control would keep its colour: it is dimmed.

    ``THEME["native"]`` must be known before the first call: in native dark mode, a button
    that was given a colour once would keep it, and look greyed out (or not) for ever."""
    if win.IsEnabled() != on:
        win.Enable(on)
    if not THEME["native"] and isinstance(win, (wx.Button, wx.TextCtrl, wx.CheckBox,
                                                wx.RadioButton)):
        colour = Dark.FG if on else Dark.DISABLED
        if win.GetForegroundColour() != colour:
            win.SetForegroundColour(colour)
            win.Refresh()


def dress(panel: wx.Window, background: wx.Colour = Dark.BG) -> None:
    """Colours of a panel filled after the theme was applied to the window. Texts keep the
    colour they were given."""
    if THEME["native"]:
        return
    panel.SetBackgroundColour(background)
    for child in _descendants(panel):
        child.SetBackgroundColour(background)
        if isinstance(child, wx.Button):
            set_enabled(child, child.IsEnabled())
        elif isinstance(child, wx.TextCtrl):
            child.SetForegroundColour(Dark.FG)
            if not getattr(child, "LOOKS_LIKE_LABEL", False):
                child.SetBackgroundColour(Dark.INPUT)


def apply_theme(win: wx.Window, native: bool) -> None:
    """Dark colours on a window and its children. In native dark mode only the
    copyable texts (which mimic a label) are recoloured."""
    for child in [win] + list(_descendants(win)):
        if getattr(child, "LOOKS_LIKE_LABEL", False):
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
    if not native:  # the copyable texts took its parent's colour before the parent changed
        for child in _descendants(win):
            if getattr(child, "LOOKS_LIKE_LABEL", False):
                child.SetBackgroundColour(child.GetParent().GetBackgroundColour())
    win.Refresh()


def _descendants(win: wx.Window):
    for c in win.GetChildren():
        yield c
        yield from _descendants(c)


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


def fit_on_screen(win: wx.TopLevelWindow, width: int, height: int) -> None:
    """Initial size (in pixels independent of the Windows scaling), limited to the screen.
    The minimum size is the room the controls need, so that they never overlap."""
    best = win.GetBestSize()
    area = wx.Display(max(0, wx.Display.GetFromWindow(win))).GetClientArea()
    w = min(max(win.FromDIP(width), best.width), int(area.width * 0.95))
    h = min(max(win.FromDIP(height), best.height), int(area.height * 0.9))
    win.SetMinSize((min(best.width, w), min(best.height, h)))
    win.SetSize((w, h))
    win.Layout()
    win.CentreOnScreen()
