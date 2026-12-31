"""Make the animations of the README (doc/images/*.gif) again, from the real windows.

    python3 tools/make_gifs.py [use] [install]

Same needs as ``make_screenshots.py``, plus KiCad 10 and its libraries, Pillow, openbox,
xdotool, gifsicle, and access to easyeda.com for the search of ``use``.
kimport and KiCad run on a virtual screen, with a made-up project and component. The pictures
of the windows are real; the pointer, the titles and the PowerShell window are drawn here.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter

from PIL import Image, ImageDraw, ImageFont

import make_screenshots as shots
from make_screenshots import IMAGES, ROOT, SCALE, THEME, WORK

WIDTH, HEIGHT, TITLE = 1100, 720, 56         # picture of a window, and the title above it
WIDE = (1200, 785)                           # KiCad needs more room: shown a little smaller
PROJECT = WORK / "my_board.kicad_pro"
SETTINGS = WORK / ".settings"
PLUGINS = SETTINGS / "kicad" / "10.0" / "plugins"
FONTS = "/usr/share/fonts/opentype/inter/Inter-{}.otf"
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
BLUE, DARK, WHITE = (59, 115, 185), (24, 26, 32), (240, 240, 244)
COMMAND = r'& "C:\Program Files\KiCad\10.0\bin\python.exe" tools\install_plugin.py'
RESULT = r"Installed in: C:\Users\you\Documents\KiCad\10.0\plugins\io.github.kimport.importer"


# ------------------------------------------------------------------ the animation
class Film:
    """Pictures of a window under a title, with a pointer that moves and clicks."""

    def __init__(self):
        self.frames, self.times = [], []
        self.picture = Image.new("RGB", (WIDTH, HEIGHT), DARK)
        self.pointer = (WIDTH * 0.6, HEIGHT * 0.75)
        self.number, self.text, self.file = "", "", ""
        self.ratio = 1.0                     # size in the film / size on the screen

    def title(self, number: str, text: str) -> None:
        self.number, self.text = number, text

    def take(self, size=(WIDTH, HEIGHT)) -> None:
        """Picture of the top left corner of the screen."""
        crop = f"{size[0] * SCALE}x{size[1] * SCALE}+0+0"
        data = subprocess.run(["import", "-window", "root", "-crop", crop, "+repage", "ppm:-"],
                              check=True, capture_output=True).stdout
        self.picture = Image.open(io.BytesIO(data)).convert("RGB").resize(
            (WIDTH, HEIGHT), Image.LANCZOS)
        self.ratio = WIDTH / size[0]

    def hold(self, ms: int, ring: float = 0) -> None:
        """Add a frame. ``ring``: radius of the circle around a click."""
        frame = Image.new("RGB", (WIDTH, TITLE + HEIGHT), DARK)
        frame.paste(self.picture, (0, TITLE))
        draw = ImageDraw.Draw(frame)
        draw.ellipse((16, 13, 46, 43), fill=BLUE)
        draw.text((31, 28), self.number, WHITE, ImageFont.truetype(FONTS.format("Bold"), 18), "mm")
        draw.text((60, 28), self.text, WHITE, ImageFont.truetype(FONTS.format("SemiBold"), 20), "lm")
        x, y = self.pointer[0], self.pointer[1] + TITLE
        if ring:
            draw.ellipse((x - ring, y - ring, x + ring, y + ring), outline=(255, 190, 60), width=4)
        if self.file:
            font = ImageFont.truetype(FONTS.format("Medium"), 16)
            draw.rounded_rectangle((x + 12, y + 14, x + 46 + font.getlength(self.file), y + 46), 6,
                                   fill=(250, 214, 120), outline=(120, 95, 40))
            draw.text((x + 29, y + 30), self.file, (40, 32, 10), font, "lm")
        arrow = [(0, 0), (0, 21), (5, 16.5), (8.5, 24.5), (12, 23), (8.5, 15), (15, 15)]
        draw.polygon([(x + a, y + b) for a, b in arrow], fill="white", outline="black")
        self.frames.append(frame)
        self.times.append(ms)

    def move(self, x: float, y: float) -> None:
        """Move the pointer to a point of the screen."""
        x0, y0 = self.pointer
        x, y = x * self.ratio, y * self.ratio
        for i in range(1, 9):
            t = i / 8
            t = t * t * (3 - 2 * t)          # slow at both ends
            self.pointer = (x0 + (x - x0) * t, y0 + (y - y0) * t)
            self.hold(50)

    def click(self, x: float, y: float, times: int = 1) -> None:
        self.move(x, y)
        self.hold(250)
        for _ in range(times):
            for ring in (10, 17, 24):
                self.hold(70, ring)

    def save(self, name: str) -> None:
        """One palette for the whole film: no flicker. A colour counts for little more when it
        covers a large area, or the greys of the window would take the place of the others."""
        colours = Counter()
        for frame in self.frames[::4]:
            for count, (r, g, b) in frame.getcolors(WIDTH * frame.height):
                colours[r & 252, g & 252, b & 252] += count
        dots = [c for c, count in colours.items() for _ in range(int(count ** 0.4))]
        sheet = Image.new("RGB", (len(dots), 1))
        sheet.putdata(dots)
        palette = sheet.quantize(255, method=Image.Quantize.MEDIANCUT)
        frames = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in self.frames]
        path = IMAGES / name
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=self.times, loop=0)
        subprocess.run(["gifsicle", "-O3", "--batch", str(path)], check=True)
        print(f"{path}: {sum(self.times) / 1000:.0f} s, {path.stat().st_size / 1e6:.1f} MB")


# ------------------------------------------------------------------ KiCad
def xdo(*args) -> None:
    subprocess.run(["xdotool", *map(str, args)], check=True, capture_output=True)


def click(x: int, y: int, wait: float = 1) -> None:
    xdo("mousemove", x * SCALE, y * SCALE, "click", 1)
    time.sleep(wait)


def window(title: str, x: int, y: int, width: int, height: int) -> None:
    """Wait for the window with this title, then put it in its place."""
    found = subprocess.run(["xdotool", "search", "--sync", "--onlyvisible", "--name", title],
                           check=True, capture_output=True, text=True, timeout=40).stdout.split()
    xdo("windowsize", "--sync", found[-1], width * SCALE, height * SCALE)
    xdo("windowmove", found[-1], x * SCALE, y * SCALE)
    xdo("windowactivate", found[-1])
    xdo("mousemove", 2, WIDE[1] * SCALE - 2)     # no tooltip
    time.sleep(4)                            # drawn again


def kicad_settings(api: bool) -> None:
    """Settings of a KiCad that has already been started once, without any library."""
    folder = SETTINGS / "10.0"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "kicad_common.json").write_text(json.dumps({
        "api": {"enable_server": api},
        "do_not_show_again": {"update_check_prompt": True, "data_collection_prompt": True}}))
    for kind in ("sym", "fp", "design_block"):
        table = folder / f"{kind.replace('_', '-')}-lib-table"
        table.write_text(f"({kind}_lib_table (version 7))")


def install_plugin() -> None:
    """Install the plugin the way it is on Windows: as an executable."""
    subprocess.run([sys.executable, str(ROOT / "tools" / "install_plugin.py"), "--dest",
                    str(PLUGINS)], check=True, capture_output=True)
    folder = PLUGINS / "io.github.kimport.importer"
    launcher = folder / "kimport.sh"
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} "$(dirname "$0")/kimport_action.py"\n')
    launcher.chmod(0o755)
    manifest = json.loads((folder / "plugin.json").read_text())
    manifest["runtime"]["type"] = "exec"
    manifest["actions"][0]["entrypoint"] = launcher.name
    (folder / "plugin.json").write_text(json.dumps(manifest))


# ------------------------------------------------------------------ film 1: use
def use() -> None:
    sys.path[:0] = [str(ROOT), str(ROOT / "plugin"), str(ROOT / "tests")]
    import wx

    import fixtures
    import window.main_window as mw

    film = Film()
    app = wx.App()
    frame = mw.MainFrame()
    frame.SetSize((WIDTH, HEIGHT))
    frame.SetPosition((0, 0))
    frame.Show()
    frame.WarpPointer(2, HEIGHT - 2)

    def middle(control, x=None):
        rect = control.GetScreenRect()
        return rect.x + (rect.width / 2 if x is None else x), rect.y + rect.height / 2

    def scenario():
        page = frame.libraries_page              # not in the film: a library with two parts
        page.project.SetPath(str(WORK))
        page.root.SetPath(str(WORK / "libs"))
        page.fields["name"].SetValue("MyLib")
        page.save()
        frame.restart.hide()
        downloads = WORK / "downloads"
        downloads.mkdir()
        frame.add_archives([fixtures.generic(downloads, "LM4040"),
                            fixtures.samacsys(downloads, "TPS62130RGTR")])
        yield
        frame.stage(list(frame.session.rows))
        yield
        frame.apply_changes()
        yield
        frame.review_page.say("")
        frame.go(mw.IMPORT)
        page = frame.import_page
        page.refresh(select=[])
        page.say("")
        page.drop.SetFocus()
        yield

        film.title("1", "Look for a part number: in your libraries, KiCad's and EasyEDA")
        film.take()
        film.hold(700)
        film.click(*middle(page.search))
        for i in range(2, 9, 2):
            page.search.SetValue("TPS62130"[:i])
            yield
            film.take()
            film.hold(150)
        film.click(*middle(page.search_btn))
        page.on_search(None)
        while frame.search_worker.busy:          # EasyEDA answers from the internet
            yield
        yield
        film.take()
        film.hold(3200)
        back = next(c for c in page.results.GetChildren()
                    if isinstance(c, wx.Button) and c.GetLabel().startswith("Back"))
        film.click(*middle(back))
        page.search.SetValue("")
        page.show_archives()
        page.drop.SetFocus()
        yield

        film.title("1", "Or drop the .zip you downloaded")
        film.take()
        film.file = "KX4812.zip"
        film.hold(900)
        film.move(*middle(page.drop))
        film.hold(400)
        film.file = ""
        frame.add_archives([shots.archive(downloads, "KX4812", shots.regulator("KX4812"))])
        yield
        film.title("1", "kimport finds where it comes from and what is inside")
        film.take()
        film.hold(1900)
        film.click(*middle(page.import_btn))
        frame.stage(page.selected())
        yield

        page = frame.standardize_page
        film.title("2", "Compare before and after: every fix is listed")
        film.take()
        film.hold(3000)
        film.title("2", "When kimport is not sure, it asks: here, the 3D model lies on its side")
        film.hold(1700)
        fix = next(f for f in page.selected().plan.standard.fixes if f.rule == "model")
        box = next(c for c in page.fixes.GetChildren()
                   if isinstance(c, wx.CheckBox) and c.GetLabel().startswith("3D model"))
        film.click(*middle(box, 12))
        frame.set_fixes(page.selected(), [fix], True)
        yield
        film.take()
        film.hold(2000)
        following = next(c for c in page.main.GetChildren()
                         if isinstance(c, wx.Button) and c.GetLabel().startswith("Next"))
        film.click(*middle(following))
        frame.go(mw.REVIEW)
        yield

        page = frame.review_page
        page.shown_key = next(g.key for g in page.groups if g.staged)
        page.refresh()
        yield
        film.title("3", "Nothing is written yet: check, then click Apply")
        film.take()
        film.hold(2600)
        film.click(*middle(page.apply_btn))
        frame.apply_changes()
        yield
        film.title("3", "Written, after a backup of the files it changes")
        film.take()
        film.hold(2200)

    shots.play(app, frame, scenario())

    kicad_settings(api=False)
    schematic = PROJECT.with_suffix(".kicad_sch")
    schematic.write_text('(kicad_sch (version 20250114) (generator "demo") (paper "A4") '
                         '(uuid "11111111-1111-1111-1111-111111111112") (lib_symbols) '
                         '(sheet_instances (path "/" (page "1"))))')
    subprocess.run(["kicad-cli", "sch", "upgrade", str(schematic)], check=True, capture_output=True)
    kicad = subprocess.Popen(["eeschema", str(schematic)])
    window("Schematic Editor", 0, 0, *WIDE)
    click(700, 500)
    xdo("key", "a")                              # "Place symbols"
    time.sleep(4)
    film.title("4", "Ready in KiCad, with its footprint already chosen")
    film.take(WIDE)
    film.hold(4000)
    kicad.kill()
    film.save("kimport_use.gif")


# ------------------------------------------------------------------ film 2: install
def powershell(film: Film, command: str, result: str = "") -> None:
    """Draw a PowerShell window with the command to run."""
    film.picture = Image.new("RGB", (WIDTH, HEIGHT), DARK)
    draw = ImageDraw.Draw(film.picture)
    font = ImageFont.truetype(MONO, 17)
    draw.rounded_rectangle((60, 180, WIDTH - 60, 480), 10, fill=(12, 12, 16), outline=(80, 80, 90))
    draw.rounded_rectangle((60, 180, WIDTH - 60, 218), 10, fill=(46, 48, 56))
    draw.text((80, 199), "PowerShell, in the kimport folder", WHITE,
              ImageFont.truetype(FONTS.format("Medium"), 15), "lm")
    draw.text((80, 250), "PS C:\\kimport>", (120, 170, 235), font, "lm")
    draw.text((80, 284), command, WHITE, font, "lm")
    draw.text((80, 330), result, (125, 195, 140), font, "lm")


def install() -> None:
    kicad_settings(api=False)
    film = Film()
    board = PROJECT.with_suffix(".kicad_pcb")
    board.write_text(
        '(kicad_pcb (version 20241229) (generator "demo") (general (thickness 1.6)) (paper "A4") '
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) (7 "B.SilkS" user) '
        '(1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user) (31 "F.CrtYd" user) '
        '(35 "F.Fab" user)) (gr_rect (start 120 80) (end 170 115) (stroke (width 0.1) '
        '(type default)) (fill no) (layer "Edge.Cuts") '
        '(uuid "11111111-1111-1111-1111-111111111111")))')
    subprocess.run(["kicad-cli", "pcb", "upgrade", str(board)], check=True, capture_output=True)

    kicad = subprocess.Popen(["kicad", str(PROJECT)])
    window("KiCad 10", 0, 0, *WIDE)
    film.title("1", "In KiCad, open Preferences > Plugins and check \"Enable KiCad API\"")
    film.take(WIDE)
    film.hold(900)
    film.click(222, 12)                          # menu "Preferences"
    xdo("key", "ctrl+comma")
    window("Preferences", 0, 0, *WIDE)
    film.take(WIDE)
    film.hold(700)
    film.click(56, 296)                          # "Plugins"
    click(56, 296)
    film.take(WIDE)
    film.hold(500)
    film.click(237, 94)                          # "Enable KiCad API"
    click(237, 94)
    film.take(WIDE)
    film.hold(900)
    film.click(1140, 761)                        # "OK"
    click(1140, 761, wait=2)
    kicad.terminate()
    kicad.wait()

    film.title("2", "Close KiCad, then run the install command in PowerShell")
    film.pointer = (WIDTH * 0.7, HEIGHT * 0.8)
    powershell(film, "")
    film.hold(700)
    for i in range(4, len(COMMAND) + 4, 4):
        powershell(film, COMMAND[:i])
        film.hold(60)
    film.hold(600)
    powershell(film, COMMAND, RESULT)
    film.hold(2200)
    install_plugin()

    kicad = subprocess.Popen(["kicad", str(PROJECT)])
    window("KiCad 10", 0, 0, *WIDE)
    xdo("key", "ctrl+p")
    window("PCB Editor", 0, 0, *WIDE)
    film.title("3", "Start KiCad: the button is in the toolbar of the PCB editor")
    film.take(WIDE)
    film.hold(1200)
    film.click(1152, 44, times=3)
    click(1152, 44)
    window("kimport", 60, 0, 1080, WIDE[1])

    film.title("4", "Choose a folder for your library, click Save: that's it")
    film.take(WIDE)
    film.hold(1200)
    film.click(500, 297)                         # "Root folder"
    click(500, 297)
    xdo("type", str(WORK / "libs"))
    xdo("mousemove", 2, WIDE[1] * SCALE - 2)     # no tooltip
    time.sleep(1)
    film.take(WIDE)
    film.hold(700)
    film.click(111, 662)                         # "Save"
    click(111, 662, wait=2)
    film.take(WIDE)
    film.hold(3500)
    kicad.kill()
    film.save("kimport_install.gif")


def main() -> None:
    films = {"use": use, "install": install}
    if os.environ.get("KIMPORT_CONFIG", "").startswith(str(WORK)):
        films[sys.argv[1]]()
        return
    for name in sys.argv[1:] or films:
        if WORK.exists():
            sys.exit(f"{WORK} exists: move it away first")
        SETTINGS.mkdir(parents=True)
        PROJECT.write_text("{}")
        (SETTINGS / "openbox.xml").write_text(   # no title bars
            '<openbox_config xmlns="http://openbox.org/3.4/rc"><applications>'
            '<application class="*"><decor>no</decor></application></applications></openbox_config>')
        env = {**os.environ, **THEME, "KIMPORT_CONFIG": str(SETTINGS / "config.json"),
               "KICAD_CONFIG_HOME": str(SETTINGS), "KICAD_DOCUMENTS_HOME": str(SETTINGS),
               "KICAD_CACHE_HOME": str(SETTINGS / "cache"), "LIBGL_ALWAYS_SOFTWARE": "1"}
        env.pop("KICAD_API_SOCKET", None)
        screen = f"-screen 0 {WIDE[0] * SCALE}x{WIDE[1] * SCALE}x24"
        inside = 'openbox --config-file "$1" & sleep 1; "$2" "$3" "$4"; end=$?; kill %1; exit $end'
        try:
            subprocess.run(["xvfb-run", "-a", "-s", screen, "bash", "-c", inside, "-",
                            str(SETTINGS / "openbox.xml"), sys.executable, __file__, name],
                           env=env, check=True, timeout=300)
        finally:
            shutil.rmtree(WORK)


if __name__ == "__main__":
    main()
