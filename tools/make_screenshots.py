"""Make the pictures of the README (doc/images) again, from the real window.

    python3 tools/make_screenshots.py

Linux only, with wxPython (GTK), kicad-cli, xvfb-run and ImageMagick. The window opens on a
virtual screen, at twice the usual resolution, with a made-up project and components.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "doc" / "images"
WORK = Path("/tmp/my_board")                # shown in the pictures; made for them, then deleted
SCALE, WIDTH, HEIGHT = 2, 1100, 800
THEME = {"GDK_SCALE": str(SCALE), "GTK_THEME": "Adwaita:dark", "NO_AT_BRIDGE": "1"}


# ------------------------------------------------------------------ made-up component
def step(boxes) -> str:
    """STEP file with one solid per box ((x, y, z), (x, y, z)), as edges only."""
    lines = ["#1=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));",
             "#2=(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNIT_ASSIGNED_CONTEXT((#1)) );"]
    n, solids = 10, []
    for low, high in boxes:
        corners = [(low[0] if i & 1 else high[0], low[1] if i & 2 else high[1],
                    low[2] if i & 4 else high[2]) for i in range(8)]
        for i, (x, y, z) in enumerate(corners):
            lines.append(f"#{n + i}=CARTESIAN_POINT('',({x},{y},{z}));")
            lines.append(f"#{n + 8 + i}=VERTEX_POINT('',#{n + i});")
        edges = [(a, a ^ bit) for a in range(8) for bit in (1, 2, 4) if a < a ^ bit]
        for i, (a, b) in enumerate(edges):
            lines.append(f"#{n + 16 + i}=EDGE_CURVE('',#{n + 8 + a},#{n + 8 + b},$,.T.);")
        refs = ",".join(f"#{n + 16 + i}" for i in range(len(edges)))
        lines.append(f"#{n + 28}=MANIFOLD_SOLID_BREP('',({refs}));")
        solids.append(f"#{n + 28}")
        n += 30
    lines.append(f"#{n}=ADVANCED_BREP_SHAPE_REPRESENTATION('',({','.join(solids)}),#2);")
    return "ISO-10303-21;\nDATA;\n" + "\n".join(lines) + "\nENDSEC;\nEND-ISO-10303-21;\n"


PINS = (("1", "VIN_1", "power_in", -1, 3), ("2", "VIN_2", "power_in", -1, 2),
        ("3", "EN", "input", -1, 0), ("4", "SS", "passive", -1, -3), ("5", "FB", "input", 1, -1),
        ("6", "GND", "power_in", 1, -3), ("7", "GND", "power_in", 1, -2),
        ("8", "SW", "output", 1, 3), ("9", "GND", "power_in", 1, -4))


# Answer of EasyEDA in the picture of the search.
PARTS = (("C9000001", "KX4812", "SOIC-8-EP"), ("C9000002", "KX4812-TR", "SOIC-8-EP"),
         ("C9000003", "KX4812QFN", "QFN-16"), ("C9000004", "KX4812A-TR", "SOIC-8-EP"))


def regulator(name: str) -> dict:
    """Files of a component drawn the way some providers do: short pins, thick lines,
    square pads, and a 3D model that lies on its side."""
    font = "(effects (font (size 1 1)))"
    hidden = "(effects (font (size 1.27 1.27)) (hide yes))"
    pins = "".join(
        f'(pin {kind} line (at {side * 10.16} {y * 2.54} {0 if side < 0 else 180}) (length 2.54) '
        f'(name "{label}" {font}) (number "{number}" {font}))' for number, label, kind, side, y in PINS)
    fields = "".join(f'(property "{key}" "{value}" (at 0 0 0) {hidden})' for key, value in (
        ("Footprint", "SOIC8_EP"), ("Datasheet", ""), ("Manufacturer_Name", "Example Semi"),
        ("Datasheet Link", f"https://example.com/{name}.pdf"), ("Height", "1.75")))
    symbol = (f'(kicad_symbol_lib (version 20231120) (generator "demo") (symbol "{name}" '
              f'(in_bom yes) (on_board yes) (property "Reference" "IC" (at 0 12.7 0) {font}) '
              f'(property "Value" "{name}" (at 0 -15.24 0) {font}) {fields} '
              f'(symbol "{name}_0_1" (rectangle (start -7.62 10.16) (end 7.62 -12.7) '
              f'(stroke (width 0.1) (type default)) (fill (type none)))) '
              f'(symbol "{name}_1_1" {pins})))')
    ends = [(-2.7 if i < 4 else 2.7, 1.905 - 1.27 * i if i < 4 else -1.905 + 1.27 * (i - 4))
            for i in range(8)]
    pads = "".join(f'(pad "{i + 1}" smd rect (at {x} {-y}) (size 1.55 0.6) '
                   f'(layers "F.Cu" "F.Paste" "F.Mask"))' for i, (x, y) in enumerate(ends))
    box = "(stroke (width 0.3) (type solid)) (fill none)"
    footprint = (f'(footprint "SOIC8_EP" (version 20240108) (generator "demo") (layer "F.Cu") '
                 f'(fp_text reference "IC**" (at 0 0) (layer "F.SilkS") '
                 f'(effects (font (size 1.5 1.5) (thickness 0.3)))) '
                 f'(fp_text value "SOIC8_EP" (at 0 1.8) (layer "F.SilkS") '
                 f'(effects (font (size 0.8 0.8) (thickness 0.1)))) (attr smd) '
                 f'(fp_rect (start -1.6 -2.45) (end 1.6 2.45) {box} (layer "F.SilkS")) '
                 f'(fp_rect (start -1.95 -2.45) (end 1.95 2.45) {box} (layer "F.Fab")) '
                 f'(fp_rect (start -5 -4) (end 5 4) {box} (layer "F.CrtYd")) {pads}'
                 f'(pad "9" smd rect (at 0 0) (size 2.4 3.1) (layers "F.Cu" "F.Paste" "F.Mask")) '
                 f'(model "{name}.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) '
                 f'(rotate (xyz 0 0 0))))')
    solids = [((-1.95, -2.45, 0.1), (1.95, 2.45, 1.7)), ((-1.2, -1.55, 0), (1.2, 1.55, 0.1))]
    solids += [((min(x * .72, x * 1.1), y - 0.2, 0), (max(x * .72, x * 1.1), y + 0.2, 0.3))
               for x, y in ends]
    turned = [((x0, z0, -y1), (x1, z1, -y0)) for (x0, y0, z0), (x1, y1, z1) in solids]
    return {f"{name}.kicad_sym": symbol, "SOIC8_EP.kicad_mod": footprint,
            f"{name}.step": step(turned), "how-to-import.htm": "SnapEDA import instructions"}


def archive(folder: Path, name: str, files: dict) -> Path:
    path = folder / f"{name}.zip"
    with zipfile.ZipFile(path, "w") as z:
        for member, text in files.items():
            z.writestr(member, text)
    return path


# ------------------------------------------------------------------ the window
def play(app, frame, steps) -> None:
    """Run ``steps`` in the window. Each ``yield`` waits for the background tasks."""
    import wx

    def tick():
        if (frame.busy or frame.preview_worker.busy or frame.search_worker.busy
                or frame.session.preparing()):
            wx.CallLater(100, tick)
            return
        try:
            next(steps)
        except StopIteration:
            frame.Close(force=True)
            return
        wx.CallLater(700, tick)

    wx.CallLater(700, tick)
    app.MainLoop()


def take() -> None:
    sys.path[:0] = [str(ROOT), str(ROOT / "plugin"), str(ROOT / "tests")]
    import wx

    import fixtures
    import window.main_window as mw
    from kimport.search import web
    from kimport.search.kicad_libs import KicadLibraries

    app = wx.App()
    frame = mw.MainFrame()
    frame.SetSize((WIDTH, HEIGHT))
    frame.SetPosition((0, 0))
    frame.Show()
    frame.WarpPointer(2, HEIGHT - 2)                 # no tooltip in the pictures

    def grab(name: str) -> None:
        size = f"{WIDTH * SCALE}x{HEIGHT * SCALE}+0+0"
        subprocess.run(["import", "-window", "root", "-crop", size, "+repage", "-colors", "256",
                        "-depth", "8", str(IMAGES / name)], check=True)

    def scenario():
        page = frame.libraries_page
        for name in ("Connectors", "Power"):
            fixtures.local_library(WORK / "team", name, "team/3d")
        fixtures.local_library(WORK / "team", "Sensors", "${OLD_DISK}/3d")
        page.project.SetPath(str(WORK))
        page.root.SetPath(str(WORK / "libs"))        # the library lives in the project
        page.open_detect()
        page.detect.search(WORK / "team")
        yield
        grab("kimport_detect.png")
        page.close_detect()
        page.project.SetPath(str(WORK))
        page.root.SetPath(str(WORK / "libs"))        # the library lives in the project
        page.fields["name"].SetValue("MyLib")
        page.save_btn.SetFocus()
        yield
        grab("kimport_libraries.png")
        page.save()
        frame.restart.hide()
        downloads = WORK / "downloads"
        downloads.mkdir()
        old = fixtures.generic(downloads, "LM4040")
        frame.add_archives([old])
        yield
        frame.stage(list(frame.session.rows))
        yield
        frame.apply_changes()
        yield
        changed = old.with_name("LM4040_v2.zip")
        with zipfile.ZipFile(old) as a, zipfile.ZipFile(changed, "w") as b:
            for member in a.namelist():
                b.writestr(member, a.read(member).replace(b'"OUT"', b'"VOUT"'))
        frame.go(mw.IMPORT)
        frame.add_archives([archive(downloads, "KX4812", regulator("KX4812")), changed])
        yield
        frame.stage(list(frame.session.rows)[1:])
        yield
        page = frame.standardize_page
        grab("kimport_standardize.png")
        page.open_settings()
        yield
        grab("kimport_settings.png")
        frame.go(mw.REVIEW)
        yield
        review = frame.review_page
        review.shown_key = next(g.key for g in review.groups if g.conflicts)
        review.refresh()
        review.say("")
        yield
        grab("kimport_review.png")
        frame.go(mw.IMPORT)
        kicad, frame.session.finder.kicad = frame.session.finder.kicad, KicadLibraries(None)
        web.fetch = lambda url, form=None: json.dumps(fixtures.easyeda_answer(*(
            {**fixtures.easyeda_part(number, name, Manufacturer="Example Semi", package=package),
             "description": "Step-down regulator"} for number, name, package in PARTS))).encode()
        frame.import_page.search.SetValue("KX4812")
        frame.import_page.on_search(None)
        yield
        frame.import_page.results.list.Select(1)
        yield
        grab("kimport_search.png")
        frame.session.finder.kicad = kicad
        frame.add_search_folder(str(fixtures.personal_libraries(WORK / "team_libraries")))
        frame.import_page.open_sources()
        yield
        grab("kimport_sources.png")

    play(app, frame, scenario())


def main() -> None:
    if os.environ.get("KIMPORT_CONFIG", "").startswith(str(WORK)):
        take()
        return
    if WORK.exists():
        sys.exit(f"{WORK} exists: move it away first")
    WORK.mkdir()
    (WORK / "my_board.kicad_pro").write_text("{}")
    env = {**os.environ, **THEME, "KIMPORT_CONFIG": str(WORK / ".settings" / "config.json"),
           "KICAD_CONFIG_HOME": str(WORK / ".settings")}
    env.pop("KICAD_API_SOCKET", None)
    screen = f"-screen 0 {WIDTH * SCALE}x{HEIGHT * SCALE}x24"
    try:
        subprocess.run(["xvfb-run", "-a", "-s", screen, sys.executable, __file__], env=env,
                       check=True, timeout=120)
    finally:
        shutil.rmtree(WORK)


if __name__ == "__main__":
    main()
