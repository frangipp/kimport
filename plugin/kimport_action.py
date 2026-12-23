"""Entry point of the "Import components" action (launched by KiCad through the IPC API)."""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Installed: the kimport package is copied next to this script.
# Development: it is in the parent folder (repository root).
for p in (HERE, HERE.parent):
    if (p / "kimport" / "__init__.py").is_file():
        sys.path.insert(0, str(p))
        break

from window.main_window import run  # noqa: E402

if __name__ == "__main__":
    run()
