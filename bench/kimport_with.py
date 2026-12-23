import sys
from pathlib import Path
R = Path(__file__).resolve().parents[1]; sys.path[:0] = [str(R), str(R / "plugin")]
import window.main_window as mw
mw.kicad_pid = lambda: int(sys.argv[1])
mw.run()
