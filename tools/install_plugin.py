"""Install (or update) the kimport plugin in KiCad 10's IPC plugins folder.

Usage:
    python tools/install_plugin.py            # folder detected automatically
    python tools/install_plugin.py --dest DIR # explicit "plugins" folder
    python tools/install_plugin.py --uninstall

The default folder is <Documents>/KiCad/10.0/plugins (a Documents folder redirected
by OneDrive is handled).
"""

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kimport.kicad_env import plugins_dir  # noqa: E402

FOLDER = "io.github.kimport.importer"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", help="KiCad plugins folder")
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()

    base = Path(args.dest) if args.dest else plugins_dir()
    target = base / FOLDER
    if args.uninstall:
        if target.exists():
            shutil.rmtree(target)
            print(f"Uninstalled: {target}")
        return 0

    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(ROOT / "plugin", target, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "kimport", target / "kimport",
                    ignore=shutil.ignore_patterns("__pycache__"))
    print(f"Installed in: {target}")
    print("In KiCad: Preferences > Plugins > check \"Enable KiCad API\", then restart.")
    print("The \"Import components\" button appears in the PCB editor toolbar")
    print("(on first launch KiCad prepares the Python environment: wait a little).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
