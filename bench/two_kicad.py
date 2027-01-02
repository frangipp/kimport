"""Two real KiCad, each with its real kimport; then each KiCad opens another project."""
import base64, ctypes, glob, json, os, shutil, subprocess, tempfile, time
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
_ask, _last = ask_project_dir, [None]
def ask_project_dir(current="", pid=None, timeout=3.0):
    import time, tempfile
    from kimport.kicad import env
    t = time.time(); state = [None, None]
    def note(now):
        if now != _last[0]:
            _last[0] = now
            with open(os.path.join(tempfile.gettempdir(), f"kimport-{os.getpid()}.log"), "a", encoding="utf-8") as f:
                print(time.strftime("%X"), *now, file=f, flush=True)
    try:
        note(("asking", pid, current, [env._title(w) for w in env._windows_of(pid)] if pid else None, shown_project(pid)))
        r = _ask(current, pid, timeout)
        dt = time.time() - t
        if str(r) != current or dt > .3: note(("answer", str(r), "%.2f s" % dt))
        _last[0] = _last[0] if r is None else ("asking", pid, str(r), [env._title(w) for w in env._windows_of(pid)] if pid else None, shown_project(pid))
        return r
    except BaseException as e:
        note(("error", repr(e))); raise
''')
with open(inst / "window" / "main_window.py", "a", encoding="utf-8") as f:
    f.write('''
PROJECT_CHECK = 40
_note, _was = MainFrame._note_project, [None]
def _noted(self):
    import tempfile
    _note(self)
    now = (self.project_note.open, self.project_note.text if self.project_note.open else "", self.session.cfg.project_dir, self.kicad_project, self.keep_project)
    if now != _was[0]:
        _was[0] = now
        with open(os.path.join(tempfile.gettempdir(), f"kimport-{os.getpid()}.log"), "a", encoding="utf-8") as f:
            print(time.strftime("%X"), "BANNER", *now, file=f, flush=True)
MainFrame._note_project = _noted
''')
work = Path(r"C:\work")
demos = Path(r"C:\Program Files\KiCad\10.0\share\kicad\demos")
if not demos.is_dir():
    print("no demos installed: download"); z = Path(tempfile.gettempdir()) / "demos.zip"
    subprocess.run(["curl.exe", "-sSL", "-o", str(z), "https://gitlab.com/kicad/code/kicad/-/archive/10.0.3/kicad-10.0.3.zip?path=demos"], check=True)
    shutil.unpack_archive(z, work / "demos"); demos = next((work / "demos").rglob("demos"))
pro = {}
for f in sorted(demos.rglob("*.kicad_pro")):
    if f.with_suffix(".kicad_pcb").is_file() and f.stem not in pro and " " not in str(f.relative_to(demos)):
        shutil.copytree(f.parent, work / f.stem, dirs_exist_ok=True); pro[f.stem] = work / f.stem / f.name
print({n: f.with_suffix(".kicad_pcb").stat().st_size // 1000 for n, f in pro.items()}, flush=True)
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
            if w[2] == "File Open Warning": print("  dialog", texts(w[0], answer[0]), flush=True); time.sleep(1)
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
answer = ["&Open Anyway"]
def main_title(name, k): return lambda w: w[1] == k.pid and w[2].startswith(name) and "KiCad 10" in w[2]
def start(name=None):
    k = subprocess.Popen([str(B / "kicad.exe")] + ([str(pro[name])] if name else []))
    print("===== start", name, k.pid, flush=True)
    main = wait(main_title(name or "", k), str(name)); time.sleep(5); front(main)
    return k, main
def kimport(k, main, name):
    front(main); pg.hotkey("ctrl", "p")
    ed = wait(lambda w: w[1] == k.pid and "PCB Editor" in w[2] and name in w[2], name + " editor", 120)
    time.sleep(12); front(ed); shot(name + "-editor")
    old = {w[0] for w in windows()}
    pg.click(*icon()); pg.moveRel(0, 300)
    kim = wait(lambda w: w[2].startswith("kimport") and w[0] not in old, name + " kimport", 60); time.sleep(4)
    return kim
def switch(k, main, to, kim=None, label=""):
    print("===== switch", k.pid, "to", pro[to], time.strftime("%X"), flush=True)
    front(main); pg.hotkey("ctrl", "o"); time.sleep(3)
    pg.write(str(pro[to]), interval=.01); pg.press("enter"); time.sleep(1)
    wait(main_title(pro[to].stem, k), "title " + to, 40)
    time.sleep(10); print([w for w in windows() if w[1] == k.pid]); shot(to + "-main")
    if kim: front(kim, 500, 100, 1200, 850); shot(to + "-kimport")
def show():
    for f in glob.glob(os.path.join(tempfile.gettempdir(), "kimport-*.log")):
        print("-----", f); print(Path(f).read_text(encoding="utf-8"))
    s = json.loads((cfg / "kicad.json").read_text(encoding="utf-8"))["system"]; print({k: s[k] for k in ("file_history", "open_projects")}, flush=True)
try:
    N = sorted(pro, key=lambda n: pro[n].with_suffix(".kicad_pcb").stat().st_size); a, b, c, d = N[0], N[1], N[-1], N[2]
    for n in "xyz": pro[n] = Path(shutil.copytree(pro[b].parent, work / n)) / pro[b].name
    def ask(label):
        from kimport.kicad import api
        os.environ["KICAD_API_SOCKET"] = "ipc://" + str(Path(tempfile.gettempdir()) / "kicad" / "api.sock"); os.environ["KICAD_API_TOKEN"] = "other"
        done = []; t = time.time()
        def run():
            try: done.append(api.request(os.environ["KICAD_API_SOCKET"], api.project_request("other"), 3))
            except Exception as e: done.append(e)
        import threading; th = threading.Thread(target=run, daemon=True); th.start(); th.join(8)
        print("  API with a wrong token,", label, done, round(time.time() - t, 2), "s", flush=True)
    stem = pro[b].stem; pro_name = dict(pro)
    first = start("x") if False else None
    def open_(n):
        k = subprocess.Popen([str(B / "kicad.exe"), str(pro[n])]); print("===== start", n, k.pid, time.strftime("%X"), flush=True)
        main = wait(main_title(stem, k), n); time.sleep(5); return k, main
    first = open_("x"); k1 = kimport(*first, stem)
    second = open_("y"); k2 = kimport(*second, stem); ask("idle"); shot("both"); show()
    switch(*second, "z", k2)
    front(first[1]); pg.hotkey("ctrl", "o"); time.sleep(3); ask("KiCad 1 has the Open dialog"); pg.press("esc"); time.sleep(1)
    switch(*second, c, k2); switch(*second, "y", k2); switch(*first, d, k1)
finally:
    shot("end"); show()
