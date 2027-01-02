"""Two real KiCad, each with its real kimport; then each KiCad opens another project."""
import base64, ctypes, glob, json, os, subprocess, tempfile, time
from ctypes import wintypes as W
from pathlib import Path
import numpy as np
import pyautogui as pg
from PIL import Image, ImageGrab
pg.FAILSAFE = False
root = Path(__file__).resolve().parents[1]
B = Path(r"C:\Program Files\KiCad\10.0\bin")
u = ctypes.windll.user32
out = root / "out"; out.mkdir(exist_ok=True)
cfg = Path(os.environ["APPDATA"]) / "kicad" / "10.0"; cfg.mkdir(parents=True, exist_ok=True)
flags = dict(data_collection_prompt=True, env_var_overwrite_warning=True, migrate_wrl_prompt=True,
             scaled_3d_models_warning=True, update_check_prompt=True, zone_fill_warning=True)
(cfg / "kicad_common.json").write_text(json.dumps({"api": {"enable_server": True, "interpreter_path": str(B / "pythonw.exe")}, "do_not_show_again": flags, "graphics": {"canvas_type": 2, "antialiasing_mode": 0}, "meta": {"version": 6}}))
for t in ("sym", "fp", "design-block"):
    (cfg / f"{t}-lib-table").write_text(f"({t.replace('-', '_')}_lib_table (version 7))")
print(subprocess.run([B / "python.exe", root / "tools" / "install_plugin.py"], text=True, capture_output=True))
from sys import path; path.insert(0, str(root))
from kimport.kicad.env import plugins_dir
inst = plugins_dir() / "io.github.kimport.importer"
with open(inst / "kimport" / "kicad" / "api.py", "a", encoding="utf-8") as f:
    f.write('''
_ask = ask_project_dir
def ask_project_dir(current="", pid=None, timeout=3.0):
    import time, tempfile
    from kimport.kicad import env
    with open(os.path.join(tempfile.gettempdir(), f"kimport-{pid}.log"), "a", encoding="utf-8") as f:
        try:
            titles = [env._title(w) for w in env._windows_of(pid)] if pid else None
            name = shown_project(pid)
            print(time.strftime("%X"), "pid", pid, "current", current, "titles", titles, "name", name, "recent", recent_project(name, current), file=f, flush=True)
            t = time.time(); r = _ask(current, pid, timeout)
            print("   ->", r, round(time.time() - t, 2), "s", os.environ.get("KICAD_API_SOCKET"), file=f, flush=True)
            return r
        except BaseException as e:
            print("   !!", repr(e), file=f, flush=True); raise
''')
work = Path(r"C:\work")
pro = {}
for n in ("board_a", "board_b", "board_c", "board_d"):
    d = work / n; d.mkdir(parents=True, exist_ok=True)
    pro[n] = d / f"{n}.kicad_pro"; pro[n].write_text("{}")
    (d / f"{n}.kicad_pcb").write_text('(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0") (general (thickness 1.6)) (paper "A4") (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)))')
    subprocess.run([B / "kicad-cli.exe", "pcb", "upgrade", d / f"{n}.kicad_pcb"], capture_output=True)
    print(n, [f.name for f in d.iterdir()])
    for f in d.glob("~*"): f.unlink()

def texts(h, click=""):
    found = []
    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def look(c, _):
        b = ctypes.create_unicode_buffer(300); u.SendMessageTimeoutW(W.HWND(c), 13, 300, b, 2, 200, None)
        if b.value: found.append(b.value)
        if b.value == click: u.PostMessageW(W.HWND(c), 0xF5, 0, 0)
        return True
    u.EnumChildWindows(W.HWND(h), look, 0); return found
def windows():
    found = []
    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def look(h, _):
        o = W.DWORD(); u.GetWindowThreadProcessId(W.HWND(h), ctypes.byref(o))
        if u.IsWindowVisible(W.HWND(h)):
            t = ctypes.create_unicode_buffer(300); u.GetWindowTextW(W.HWND(h), t, 300)
            if t.value: found.append((h, o.value, t.value))
        return True
    u.EnumWindows(look, 0); return found
def wait(what, end, timeout=90):
    t = time.time()
    while time.time() - t < timeout:
        for w in windows():
            if w[2] == "File Open Warning": print("  dialog", texts(w[0], "&Open Anyway"), flush=True); time.sleep(1)
            if what(w): print("  found", w, round(time.time() - t, 1), "s", flush=True); return w
        time.sleep(.3)
    shot("missing-" + end); print("  MISSING", end, [(w, texts(w[0])[:12]) for w in windows()], flush=True); raise SystemExit("missing " + end)
def front(w, x=0, y=0, cx=1400, cy=850):
    u.keybd_event(0x12, 0, 0, 0); u.SetForegroundWindow(W.HWND(w[0])); u.keybd_event(0x12, 0, 2, 0)
    u.ShowWindow(W.HWND(w[0]), 9); u.MoveWindow(W.HWND(w[0]), x, y, cx, cy, True); time.sleep(1.5)
n = [0]
def shot(name):
    n[0] += 1; i = ImageGrab.grab().convert("RGB"); f = out / f"{n[0]:02d}-{name}.jpg"
    i.resize((i.width * 2 // 3, i.height * 2 // 3)).save(f, quality=55)
    d = base64.b64encode(f.read_bytes()).decode()
    for k in range(0, len(d), 4000): print("IMG", f.name, d[k:k + 4000])
def icon():
    """Place of the button of kimport on the screen."""
    best = (1e9, None)
    s = np.asarray(ImageGrab.grab().convert("RGB")).astype(float)[:130]
    for f in glob.glob(str(inst / "icons" / "kimport-24.png")):
        i = np.asarray(Image.open(f).convert("RGBA")).astype(float); a = i[..., 3] > 200
        h, w = a.shape
        for y in range(s.shape[0] - h):
            for x in range(0, s.shape[1] - w):
                d = np.abs(s[y:y + h, x:x + w][a][::7] - i[..., :3][a][::7]).mean()
                if d < best[0]: best = (d, (x + w // 2, y + h // 2))
    print("  icon", best, flush=True); return best[1]
def start(name):
    print("=====", name, flush=True)
    k = subprocess.Popen([str(B / "kicad.exe"), str(pro[name])])
    main = wait(lambda w: w[1] == k.pid and w[2].startswith(name) and "KiCad 10" in w[2], name)
    time.sleep(6); front(main); shot(name + "-main")
    pg.hotkey("ctrl", "p")
    ed = wait(lambda w: w[1] == k.pid and "PCB Editor" in w[2] and name in w[2], name + " editor", 120)
    time.sleep(10); front(ed); shot(name + "-editor")
    old = {w[0] for w in windows()}
    pg.click(*icon()); pg.moveRel(0, 300)
    kim = wait(lambda w: w[2].startswith("kimport") and w[0] not in old, name + " kimport", 60)
    time.sleep(6); shot(name + "-kimport")
    return k, main, kim
def switch(k, main, kim, to):
    print("===== switch to", to, flush=True)
    front(main); pg.hotkey("ctrl", "o"); time.sleep(4); shot("dialog")
    pg.write(str(pro[to]), interval=.02); pg.press("enter")
    wait(lambda w: w[1] == k.pid and w[2].startswith(to) and "KiCad 10" in w[2], "title " + to, 40)
    time.sleep(12); print(windows()); front(main); shot(to + "-main"); front(kim, 500, 100, 1200, 850); shot(to + "-kimport")
def show():
    for f in glob.glob(os.path.join(tempfile.gettempdir(), "kimport-*.log")):
        print("-----", f); text = Path(f).read_text(encoding="utf-8").splitlines(); print("\n".join(text[:4] + ["..."] + text[-24:]))
    s = json.loads((cfg / "kicad.json").read_text(encoding="utf-8"))["system"]; print(s, flush=True)
try:
    first = start("board_a"); second = start("board_b")
    print(windows()); show()
    switch(*second, "board_c"); show()
    switch(*first, "board_d"); show()
finally:
    shot("end"); show()
