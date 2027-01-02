"""Finds the KiCad environment: configuration folders, executables, the KiCad
process that launched the plugin."""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path
from typing import List, Optional

KICAD_VERSION = "10.0"


def config_dir(version: str = KICAD_VERSION) -> Path:
    """KiCad user configuration folder (global tables, kicad_common.json)."""
    override = os.environ.get("KICAD_CONFIG_HOME")
    if override:
        return Path(override) / version
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "kicad" / version
    if system == "Darwin":
        return Path.home() / "Library" / "Preferences" / "kicad" / version
    xdg = os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))
    return Path(xdg) / "kicad" / version


def _known_folder(guid: tuple) -> Optional[Path]:
    """Windows known folder (SHGetKnownFolderPath), OneDrive redirection included."""
    if platform.system() != "Windows":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        fid = GUID(guid[0], guid[1], guid[2], (ctypes.c_ubyte * 8)(*guid[3]))
        buf = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None,
                                                      ctypes.byref(buf)) == 0:
            path = Path(buf.value)
            ctypes.windll.ole32.CoTaskMemFree(buf)
            return path
    except Exception:
        pass
    return None


FOLDERID_DOCUMENTS = (0xFDD39AD0, 0x238F, 0x46AF, (0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
FOLDERID_DOWNLOADS = (0x374DE290, 0x123F, 0x4565, (0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))


def documents_dir() -> Path:
    """Actual Documents folder (follows the OneDrive redirection on Windows)."""
    return _known_folder(FOLDERID_DOCUMENTS) or Path.home() / "Documents"


def plugins_dir(version: str = KICAD_VERSION) -> Path:
    """IPC plugins folder (<Documents, or KICAD_DOCUMENTS_HOME>/KiCad/<version>/plugins)."""
    override = os.environ.get("KICAD_DOCUMENTS_HOME")
    return (Path(override) if override else documents_dir()) / "KiCad" / version / "plugins"


def downloads_dir() -> Path:
    return _known_folder(FOLDERID_DOWNLOADS) or Path.home() / "Downloads"


def find_kicad_cli(explicit: Optional[str] = None) -> Optional[Path]:
    """Look for the kicad-cli executable (settings, the KiCad
    whose Python runs kimport, PATH, standard locations)."""
    candidates: List[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("KIMPORT_KICAD_CLI")
    if env:
        candidates.append(Path(env))
    if platform.system() == "Windows":  # KiCad's Python is next to its executables
        candidates.append(Path(sys.base_prefix) / "kicad-cli.exe")
    which = shutil.which("kicad-cli")
    if which:
        candidates.append(Path(which))
    system = platform.system()
    if system == "Windows":
        for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("LOCALAPPDATA", "")):
            if root:
                candidates.append(Path(root) / "KiCad" / KICAD_VERSION / "bin" / "kicad-cli.exe")
                candidates.append(Path(root) / "Programs" / "KiCad" / KICAD_VERSION / "bin" / "kicad-cli.exe")
    elif system == "Darwin":
        candidates.append(Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
    else:
        candidates += [Path("/usr/bin/kicad-cli"), Path("/usr/local/bin/kicad-cli")]
    for c in candidates:
        if c and c.is_file():
            return c
    return None


def kicad_share(cli: Optional[Path]) -> Optional[Path]:
    """Folder of the libraries that come with KiCad, found from its ``kicad-cli``."""
    if cli is None:
        return None
    here = Path(cli).resolve().parent
    for share in (here.parent / "share" / "kicad", here.parent / "SharedSupport"):
        if (share / "symbols").is_dir():
            return share
    return None


# --------------------------------------------------------------------------
# Parent KiCad process (to close the plugin together with KiCad)
# --------------------------------------------------------------------------

KICAD_EXES = ("kicad", "pcbnew", "eeschema")


def kicad_pid() -> Optional[int]:
    """PID of the KiCad process that launched the plugin: first ancestor named
    kicad / pcbnew / eeschema (on Windows, the venv's python is started by an
    intermediate launcher). None outside KiCad or if not found."""
    if not os.environ.get("KICAD_API_SOCKET"):
        return None
    try:
        return find_ancestor(os.getpid(), process_table(), KICAD_EXES)
    except Exception:
        return None


def find_ancestor(pid: int, table: dict, names: tuple, depth: int = 12) -> Optional[int]:
    """First ancestor of ``pid`` whose executable name starts with one of
    ``names``. ``table``: {pid: (ppid, name)}."""
    for _ in range(depth):
        ppid = table.get(pid, (None, ""))[0]
        if not ppid or ppid == pid:
            return None
        name = Path(table.get(ppid, (None, ""))[1]).name.lower()
        if name.startswith(names):
            return ppid
        pid = ppid
    return None


def process_table() -> dict:
    """{pid: (ppid, executable name)} of every process."""
    if platform.system() == "Windows":
        return _process_table_windows()
    import subprocess
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,comm="], capture_output=True,
                         text=True, check=True).stdout
    table = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            table[int(parts[0])] = (int(parts[1]), parts[2].strip())
    return table


def _process_table_windows() -> dict:
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    table = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return table


def process_alive(pid: int) -> bool:
    if platform.system() == "Windows":
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = ctypes.c_void_p
        handle = k32.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED
        if not handle:
            return False
        try:
            return k32.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102  # WAIT_TIMEOUT
        finally:
            k32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class KicadProcess:
    """The KiCad that launched kimport.

    Its process goes on for a while after its last window has closed: ``shown`` tells when
    KiCad is closed for the user, ``running`` when it has really ended."""

    def __init__(self, pid: int):
        self.pid = pid
        self._window: Optional[int] = None      # one of its windows, asked first

    def running(self) -> bool:
        return process_alive(self.pid)

    def shown(self) -> Optional[bool]:
        """KiCad has a window on the screen, even minimised. None: no way to know."""
        if platform.system() != "Windows":
            return None
        if self._window is None or not _shows(self._window, self.pid):
            self._window = _window_of(self.pid)
        return self._window is not None


def _shows(window: int, pid: int) -> bool:
    """``window`` is a visible window of the process, with a title (its hidden helpers have
    none)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    owner = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
    return (owner.value == pid and bool(user32.IsWindowVisible(wintypes.HWND(window)))
            and user32.GetWindowTextLengthW(wintypes.HWND(window)) > 0)


def _window_of(pid: int) -> Optional[int]:
    import ctypes
    from ctypes import wintypes
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(window, _):
        if _shows(window, pid):
            found.append(window)
        return not found                        # the first one is enough

    ctypes.windll.user32.EnumWindows(look, 0)
    return found[0] if found else None


def project_of(pid: Optional[int]) -> str:
    """Folder of the project open in this KiCad, on Windows: KiCad writes it in the variable
    KIPRJMOD of its own process each time it opens a project. Empty if there is none."""
    if pid is None or platform.system() != "Windows":
        return ""
    try:
        for line in _environment(pid):
            name, _, value = line.partition("=")
            if name.upper() == "KIPRJMOD":
                return value
    except (OSError, UnicodeError):       # ended, or being changed: the next time
        pass
    return ""


def _environment(pid: int) -> List[str]:
    """The variables of another process, as they are now. Windows has no function for this: they
    are read in its memory, where psutil finds them too (64 bits only, like KiCad)."""
    import ctypes
    from ctypes import wintypes
    k32, ntdll = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("ntdll")
    k32.OpenProcess.restype = wintypes.HANDLE
    process = wintypes.HANDLE(k32.OpenProcess(0x1000 | 0x10, False, pid))  # QUERY_LIMITED | VM_READ
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())

    def read(address: int, size: int) -> bytes:
        data, done = ctypes.create_string_buffer(size), ctypes.c_size_t()
        if not k32.ReadProcessMemory(process, ctypes.c_void_p(address), data,
                                     ctypes.c_size_t(size), ctypes.byref(done)):
            raise ctypes.WinError(ctypes.get_last_error())
        return data.raw[:done.value]

    def number(address: int) -> int:
        return int.from_bytes(read(address, 8), "little")

    try:
        info = (ctypes.c_size_t * 6)()                       # PROCESS_BASIC_INFORMATION
        if ntdll.NtQueryInformationProcess(process, 0, info, ctypes.sizeof(info), None):
            raise OSError("no information on this process")
        parameters = number(info[1] + 0x20)                  # PEB.ProcessParameters
        size = min(number(parameters + 0x3F0), 1 << 20)      # EnvironmentSize
        return read(number(parameters + 0x80), size).decode("utf-16-le").split("\0")
    finally:
        k32.CloseHandle(process)
