"""Install (or update) the kimport plugin in KiCad 10's IPC plugins folder.

Usage:
    python tools/install_plugin.py            # folder detected automatically
    python tools/install_plugin.py --dest DIR # explicit "plugins" folder
    python tools/install_plugin.py --uninstall

The default folder is <Documents>/KiCad/10.0/plugins (a Documents folder redirected
by OneDrive is handled).

On Windows the plugin is declared as an executable (``kimport.cmd``, which starts KiCad's
own Python). KiCad shows the button of an executable at once, while for a "python" plugin
it first runs pip, at every start and every reload of the plugins. Elsewhere, or if KiCad's
Python is not found, ``plugin/plugin.json`` is used as it is ("python").
"""

import argparse
import json
import platform
import shutil
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kimport import checkout  # noqa: E402
from kimport.kicad.env import find_kicad_cli, plugins_dir  # noqa: E402

FOLDER = "io.github.kimport.importer"
LAUNCHER = "kimport.cmd"


def kicad_pythonw() -> Optional[Path]:
    """KiCad's windowless Python, next to kicad-cli (Windows only)."""
    cli = find_kicad_cli() if platform.system() == "Windows" else None
    exe = cli.with_name("pythonw.exe") if cli else None
    return exe if exe and exe.is_file() else None


def use_launcher(target: Path, pythonw: Path) -> None:
    """Turn the plugin installed in ``target`` into an executable plugin."""
    # KiCad may define PYTHONHOME and PYTHONPATH for its own use. The batch file waits
    # for the window to close: KiCad stays an ancestor of the process (see kicad_pid).
    exe = str(pythonw).replace("%", "%%")
    (target / LAUNCHER).write_bytes("\r\n".join((
        "@echo off", "chcp 65001 >nul", "setlocal", "set PYTHONHOME=", "set PYTHONPATH=",
        f'"{exe}" "%~dp0kimport_action.py"', "")).encode("utf-8"))
    path = target / "plugin.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["runtime"] = {"type": "exec"}
    for action in manifest["actions"]:
        action["entrypoint"] = LAUNCHER
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def install(base: Path, pythonw: Optional[Path]) -> Path:
    target = base / FOLDER
    if target.exists():
        shutil.rmtree(target)
    skip = shutil.ignore_patterns("__pycache__")
    shutil.copytree(ROOT / "plugin", target, ignore=skip)
    shutil.copytree(ROOT / "kimport", target / "kimport", ignore=skip)
    (target / checkout.INSTALLED_FROM).write_text(checkout.origin(ROOT), encoding="utf-8")
    if pythonw:
        use_launcher(target, pythonw)
    return target


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", help="KiCad plugins folder")
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()

    base = Path(args.dest) if args.dest else plugins_dir()
    if args.uninstall:
        target = base / FOLDER
        if target.exists():
            shutil.rmtree(target)
            print(f"Uninstalled: {target}")
        return 0

    pythonw = kicad_pythonw()
    print(f"Installed in: {install(base, pythonw)}")
    print("In KiCad: Preferences > Plugins > check \"Enable KiCad API\", then restart.")
    print("The \"Import components\" button appears in the PCB editor toolbar.")
    if not pythonw:
        print("(on first launch KiCad prepares the Python environment: wait a little)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
