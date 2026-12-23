"""Real KiCad closed under a real kimport: when does each window go, when does each process end."""
import ctypes, json, os, subprocess, sys, time
from ctypes import wintypes as W
from pathlib import Path
root = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(root))
from kimport.kicad.env import KicadProcess
u = ctypes.windll.user32
work = Path(os.environ["RUNNER_TEMP"]) / "w"; cfg = work / "cfg" / "10.0"; cfg.mkdir(parents=True, exist_ok=True)
flags = dict(data_collection_prompt=True, env_var_overwrite_warning=True, migrate_wrl_prompt=True,
             scaled_3d_models_warning=True, update_check_prompt=True, zone_fill_warning=True)
(cfg / "kicad_common.json").write_text(json.dumps({"api": {"enable_server": True}, "do_not_show_again": flags, "graphics": {"canvas_type": 2, "antialiasing_mode": 0}, "meta": {"version": 6}}))
for t in ("sym", "fp", "design-block"):
    (cfg / f"{t}-lib-table").write_text(f"({t.replace('-', '_')}_lib_table (version 7))")
p = work / "p"; p.mkdir(exist_ok=True); (p / "p.kicad_pro").write_text("{}")
(p / "p.kicad_pcb").write_text('(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0") (general (thickness 1.6)) (paper "A4") (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)))')
env = dict(os.environ, KICAD_CONFIG_HOME=str(work / "cfg"), KIMPORT_CONFIG=str(work / "k.json"))
def windows(pid):
    out = []
    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def look(h, _):
        o = W.DWORD(); u.GetWindowThreadProcessId(W.HWND(h), ctypes.byref(o))
        if o.value == pid and u.IsWindowVisible(W.HWND(h)):
            t, c = ctypes.create_unicode_buffer(200), ctypes.create_unicode_buffer(200)
            u.GetWindowTextW(W.HWND(h), t, 200); u.GetClassNameW(W.HWND(h), c, 200); r = W.RECT(); u.GetWindowRect(W.HWND(h), ctypes.byref(r))
            if c.value == "#32770": t.value += " | " + " ".join(texts(h))[:150]
            out.append((h, t.value, c.value, r.right - r.left, r.bottom - r.top))
        return True
    u.EnumWindows(look, 0); return out
def texts(h):
    out = []
    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def look(c, _):
        b = ctypes.create_unicode_buffer(300); u.SendMessageTimeoutW(W.HWND(c), 13, 300, b, 2, 200, None)
        if b.value: out.append(b.value)
        return True
    u.EnumChildWindows(W.HWND(h), look, 0); return out
def shot(name):
    try:
        import wx; app = wx.App(); s = wx.ScreenDC(); w, h = s.GetSize(); b = wx.Bitmap(w, h); m = wx.MemoryDC(b); m.Blit(0, 0, w, h, s, 0, 0); m.SelectObject(wx.NullBitmap); (root / "out").mkdir(exist_ok=True); b.SaveFile(str(root / "out" / (name + ".png")), wx.BITMAP_TYPE_PNG)
    except Exception as e: print("shot", e)
B = Path(r"C:\Program Files\KiCad\10.0\bin")
def run(name, cmd, editor):
    print("=====", name, flush=True)
    k = subprocess.Popen([str(x) for x in cmd], env=env); last = None; end = time.time() + 90; main = None
    while time.time() < end:
        now = windows(k.pid)
        if now != last: print("  %5.1f" % (time.time() - end + 90), now, flush=True); last = now
        if now and max(w[3] for w in now) > 600 and time.time() - end + 90 > 25: break
        time.sleep(.2)
    shot(name + "-1")
    if editor:
        main = [w for w in windows(k.pid) if w[3] > 400][0]
        u.SetForegroundWindow(W.HWND(main[0])); time.sleep(1)
        for key, up in ((17, 0), (80, 0), (80, 2), (17, 2)): u.keybd_event(key, 0, up, 0)
        time.sleep(30); print("  editor", windows(k.pid)); shot(name + "-2")
    a = subprocess.Popen([sys.executable, str(root / "bench" / "kimport_with.py"), str(k.pid)], env=env)
    time.sleep(8); K, A = KicadProcess(k.pid), KicadProcess(a.pid)
    print("  before", windows(k.pid), "kimport", windows(a.pid)); shot(name + "-3")
    big = [w for w in windows(k.pid) if w[3] > 400]
    target = main or big[0]
    t0 = time.perf_counter(); u.PostMessageW(W.HWND(target[0]), 0x10, 0, 0); state = last = None
    seen = {}
    while time.perf_counter() - t0 < 40:
        t = time.perf_counter() - t0
        state = dict(kicad_window=K.shown(), kicad_process=K.running(), kimport_window=A.shown(), kimport_process=A.running())
        for key, v in state.items():
            if seen.get(key) != v: print("  %6.2f s %s %s" % (t, key, v), flush=True); seen[key] = v
        now = windows(k.pid)
        if now != last: print("  %6.2f s" % t, [w[1:] for w in now], flush=True); last = now
        if not state["kicad_process"] and not state["kimport_process"]: break
        time.sleep(.02)
    else: shot(name + "-4")
    for q in (k, a):
        q.poll() is None and q.kill()
run("manager", [B / "kicad.exe", p / "p.kicad_pro"], False)
run("manager and PCB editor", [B / "kicad.exe", p / "p.kicad_pro"], True)
run("PCB editor alone", [B / "pcbnew.exe", p / "p.kicad_pcb"], False)
