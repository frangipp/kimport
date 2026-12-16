"""Finds the KiCad environment: configuration folders, kicad-cli, open
project."""

from __future__ import annotations

import os
import platform
import shutil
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
    """IPC plugins folder (${KICAD_DOCUMENTS_HOME}/<version>/plugins)."""
    override = os.environ.get("KICAD_DOCUMENTS_HOME")
    base = Path(override) if override else documents_dir() / "KiCad"
    return base / version / "plugins"


def downloads_dir() -> Path:
    return _known_folder(FOLDERID_DOWNLOADS) or Path.home() / "Downloads"


def find_kicad_cli(explicit: Optional[str] = None) -> Optional[Path]:
    """Look for the kicad-cli executable (settings, IPC, PATH, standard locations)."""
    candidates: List[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("KIMPORT_KICAD_CLI")
    if env:
        candidates.append(Path(env))
    # When KiCad launched the plugin, the IPC API knows where the binaries are.
    ipc = _kicad_cli_from_ipc()
    if ipc:
        candidates.append(ipc)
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


def _kicad_cli_from_ipc() -> Optional[Path]:
    if not os.environ.get("KICAD_API_SOCKET"):
        return None
    try:
        from kipy import KiCad  # type: ignore

        p = KiCad().get_kicad_binary_path("kicad-cli")
        return Path(p) if p else None
    except Exception:
        return None


def open_project_dir() -> Optional[Path]:
    """Folder of the project open in KiCad, if the plugin was launched by KiCad
    (IPC API) and ``kicad-python`` is available."""
    if not os.environ.get("KICAD_API_SOCKET"):
        return None
    try:
        from kipy import KiCad  # type: ignore

        path = KiCad().get_board().get_project().path
        return Path(path) if path else None
    except Exception:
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
