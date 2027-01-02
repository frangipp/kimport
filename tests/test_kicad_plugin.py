"""What ties kimport to KiCad: the API request and the installed plugin."""

import json
import os
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import install_plugin
from kimport import checkout
from kimport.kicad import api as kicad_api, env as kicad_env
from kimport.kicad.api import decode, encode
from kimport.kicad.env import KICAD_EXES, KicadProcess, find_ancestor, process_alive

ROOT = Path(__file__).resolve().parents[1]


def _answer(documents: bytes, status: dict) -> bytes:
    return encode({1: encode({1: "token"}), 2: encode(status),
                   3: encode({1: "type.googleapis.com/x", 2: documents})})


def test_open_project_is_read_from_the_answer():
    project = encode({1: "Demo", 2: "C:\\Users\\Zoé\\Demo"})
    board = encode({1: kicad_api.DOCTYPE_PCB, 4: "Demo.kicad_pcb", 5: project})
    assert kicad_api.project_path(_answer(encode({1: board}), {1: 1})) == "C:\\Users\\Zoé\\Demo"
    assert kicad_api.project_path(_answer(b"", {1: 1})) is None       # no board open
    with pytest.raises(kicad_api.KicadApiError, match="busy"):
        kicad_api.project_path(_answer(b"", {1: 5, 2: "busy"}))
    with pytest.raises(kicad_api.KicadApiError, match="truncated"):
        decode(b"\x0a\x05ab")


def test_request_layout():
    message = decode(kicad_api.open_documents_request("secret"))
    header, command = decode(message[1][0]), decode(message[2][0])
    assert header == {1: [b"secret"], 2: [b"kimport"]}
    assert command[1] == [b"type.googleapis.com/kiapi.common.commands.GetOpenDocuments"]
    assert decode(command[2][0]) == {1: [3]}
    assert decode(encode({1: 300})) == {1: [300]}                     # number on several bytes


def test_project_without_an_editor():
    """The folder since KiCad 10.0.7, the name before."""
    message = decode(kicad_api.project_request("secret"))
    command = decode(message[2][0])
    assert command[1] == [b"type.googleapis.com/kiapi.common.commands.ExpandTextVariables"]
    assert decode(command[2][0]) == {1: [b"\x08\x06"], 2: [b"${KIPRJMOD}\n${PROJECTNAME}"], 3: [1]}
    for text, expected in (("C:/Zoé/Demo\nDemo", ("C:/Zoé/Demo", "Demo")),
                           ("${KIPRJMOD}\nDemo", ("", "Demo")),
                           ("${KIPRJMOD}\n${PROJECTNAME}", ("", "")), ("", ("", ""))):
        assert kicad_api.project_answer(_answer(encode({1: text}), {1: 1})) == expected


class _Kicad:
    """A KiCad that gives these answers, one for each connection: a socket, or a pipe of Windows
    as the library of KiCad makes them."""

    def __init__(self, address, answers):
        self.address, self.answers, self.ready = address, answers, threading.Event()
        self.thread = threading.Thread(target=self._pipe if os.name == "nt" else self._socket,
                                       daemon=True)
        self.thread.start()
        assert self.ready.wait(5)

    @staticmethod
    def _talk(read, write, answer):
        write(b"\0SP\0\0\x31\0\0")
        assert read(8) == b"\0SP\0\0\x30\0\0"
        kind, size = struct.unpack(">BQ", read(9))
        ident = read(size)[:4]
        write(struct.pack(">BQ", 1, 4 + len(answer)) + ident + answer)

    def _socket(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(self.address)
            server.listen()
            self.ready.set()
            for answer in self.answers:
                stream = server.accept()[0].makefile("rwb", buffering=0)
                self._talk(stream.read, stream.write, answer)

    def _pipe(self):
        import _winapi as win

        def instance():
            return win.CreateNamedPipe("\\\\.\\pipe\\" + self.address, win.PIPE_ACCESS_DUPLEX, 0,
                                       win.PIPE_UNLIMITED_INSTANCES, 4096, 4096, 0, 0)

        pipe = instance()
        self.ready.set()
        for answer in self.answers:
            try:
                win.ConnectNamedPipe(pipe)
            except OSError as e:
                if e.winerror != 535:                 # the client was faster
                    raise
            following = instance()

            def read(size):
                data = b""
                while len(data) < size:
                    data += win.ReadFile(pipe, size - len(data))[0]
                return data

            self._talk(read, lambda data: win.WriteFile(pipe, data), answer)
            try:
                win.ReadFile(pipe, 1)                 # until the client has read the answer
            except OSError:
                pass
            win.CloseHandle(pipe)
            pipe = following


def test_an_older_kicad_gives_the_name_of_the_project(monkeypatch, tmp_path):
    """Before 10.0.7: the board tells the folder, else ``kicad.json`` does."""
    demo, other = tmp_path / "a" / "x", tmp_path / "b" / "y"
    for folder in demo, other:
        folder.mkdir(parents=True)
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path))
    named = _answer(encode({1: "${KIPRJMOD}\nDemo"}), {1: 1})
    no_board = _answer(b"", {1: 5, 2: "no handler available"})
    board = encode({1: kicad_api.DOCTYPE_PCB, 5: encode({1: "Demo", 2: str(other)})})
    address = str(tmp_path / "api.sock")
    monkeypatch.setenv("KICAD_API_SOCKET", f"ipc://{address}")
    kicad = _Kicad(address, [named, no_board] * 3 + [named, _answer(encode({1: board}), {1: 1})])

    settings = tmp_path / "10.0" / "kicad.json"
    assert kicad_api.ask_project_dir() is None                        # no such file
    settings.parent.mkdir()
    history = [str(p) for p in (other / "Other.kicad_pro", demo / "Demo.kicad_pro")]
    for path in history:
        Path(path).write_text("{}")
    settings.write_text(json.dumps({"system": {"open_projects": history[:1],
                                               "file_history": history}}), encoding="utf-8")
    assert kicad_api.ask_project_dir() == demo                        # of the same name only
    settings.write_text('{"system": ', encoding="utf-8")              # being written
    assert kicad_api.ask_project_dir() is None
    assert kicad_api.ask_project_dir() == other                       # a board is open
    kicad.thread.join(5)
    assert not kicad.thread.is_alive()


def test_no_project_outside_kicad(monkeypatch, tmp_path):
    monkeypatch.delenv("KICAD_API_SOCKET", raising=False)
    assert kicad_api.open_project_dir() is None
    monkeypatch.setenv("KICAD_API_SOCKET", f"ipc://{tmp_path / 'none.sock'}")
    assert kicad_api.open_project_dir(timeout=1) is None
    assert kicad_api.launch_project_dir() is None


def test_project_that_kicad_gives_at_start(monkeypatch, tmp_path):
    monkeypatch.setenv("KIPRJMOD", str(tmp_path))
    monkeypatch.delenv("KICAD_API_SOCKET", raising=False)
    assert kicad_api.launch_project_dir() is None                     # a variable of the user
    monkeypatch.setenv("KICAD_API_SOCKET", f"ipc://{tmp_path / 'none.sock'}")
    assert kicad_api.launch_project_dir() == tmp_path
    assert kicad_api.open_project_dir(timeout=1) == tmp_path          # no board open
    monkeypatch.setenv("KIPRJMOD", str(tmp_path / "gone"))
    assert kicad_api.launch_project_dir() is None


def test_plugins_dir_override(monkeypatch, tmp_path):
    monkeypatch.setenv("KICAD_DOCUMENTS_HOME", str(tmp_path))
    assert kicad_env.plugins_dir() == tmp_path / "KiCad" / "10.0" / "plugins"


def test_installed_plugin_is_complete(tmp_path):
    source = json.loads((ROOT / "plugin" / "plugin.json").read_text(encoding="utf-8"))
    target = install_plugin.install(tmp_path, None)                   # "python" plugin
    assert json.loads((target / "plugin.json").read_text(encoding="utf-8")) == source
    assert (target / "kimport" / "libraries" / "library.py").is_file()

    exe = Path("C:/Program Files/KiCad/10.0/bin/pythonw.exe")
    target = install_plugin.install(tmp_path, exe)                    # installed again: executable
    manifest = json.loads((target / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["runtime"] == {"type": "exec"}
    for action in manifest["actions"]:
        assert (target / action["entrypoint"]).is_file()
    launcher = (target / install_plugin.LAUNCHER).read_text(encoding="utf-8")
    assert f'"{exe}" "%~dp0kimport_action.py"' in launcher


COMMIT, OTHER = "1a2b3c4" + "0" * 33, "9f8e7d6" + "0" * 33


def _git(root: Path, head: str, **files: str) -> Path:
    """A made-up checkout: HEAD, and other files of git (``__`` stands for ``/``)."""
    for name, text in {"HEAD": head, **files}.items():
        path = root / ".git" / name.replace("__", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    return root


def test_branch_and_commit_of_a_checkout(tmp_path):
    def origin(name, head, **files):
        return checkout.origin(_git(tmp_path / name, head, **files))

    assert origin("branch", "ref: refs/heads/feature/x",
                  refs__heads__feature__x=COMMIT) == "branch x | 1a2b3c4"
    packed = {"packed-refs": f"# pack-refs with: peeled\n{OTHER} refs/heads/feature/x-2\n"
                             f"{COMMIT} refs/heads/feature/x"}
    assert origin("packed", "ref: refs/heads/feature/x", **packed) == "branch x | 1a2b3c4"
    assert origin("detached", COMMIT) == "commit 1a2b3c4"
    assert origin("main", "ref: refs/heads/main", refs__heads__main=COMMIT) == ""
    assert checkout.title_note(tmp_path / "main") == ""
    assert checkout.title_note(tmp_path / "branch") == " - branch x | 1a2b3c4"
    assert checkout.origin(tmp_path / "release") == ""                # no .git at all


def test_branch_and_commit_of_a_worktree(tmp_path):
    main = _git(tmp_path / "main", "ref: refs/heads/main", refs__heads__side=COMMIT,
                worktrees__side__HEAD="ref: refs/heads/side", worktrees__side__commondir="../..")
    side = tmp_path / "side"
    side.mkdir()
    (side / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'side'}\n",
                               encoding="utf-8")
    assert checkout.origin(side) == "branch side | 1a2b3c4"


def test_installed_plugin_knows_its_branch(tmp_path, monkeypatch):
    monkeypatch.setattr(checkout, "_read_git", lambda git: "branch x | 1a2b3c4")
    target = install_plugin.install(tmp_path, None)
    monkeypatch.undo()
    assert checkout.origin(target) == "branch x | 1a2b3c4"
    monkeypatch.setattr(checkout, "_read_git", lambda git: "")        # installed again from main
    assert checkout.origin(install_plugin.install(tmp_path, None)) == ""


def test_find_kicad_ancestor_through_venv_launcher():
    table = {50: (40, "python.exe"), 40: (30, r"C:\venv\Scripts\python.exe"),
             30: (1, "kicad.exe"), 1: (0, "System")}
    assert find_ancestor(50, table, KICAD_EXES) == 30
    assert find_ancestor(40, {40: (1, "explorer.exe"), 1: (0, "x")}, KICAD_EXES) is None
    assert process_alive(os.getpid())


def test_projects_with_the_same_name(monkeypatch, tmp_path):
    """Open in two KiCad for example: the lock file tells which ones are open."""
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path))
    projects = [tmp_path / name / "Demo.kicad_pro" for name in ("a", "b", "c")]
    for p in projects:
        p.parent.mkdir()
        p.write_text("{}")
    a, b, c = (p.parent for p in projects)
    (tmp_path / "10.0").mkdir()
    (tmp_path / "10.0" / "kicad.json").write_text(json.dumps(
        {"system": {"open_projects": [str(projects[1])], "file_history": [*map(str, projects)]}}))
    find = kicad_api.recent_project
    assert find("Demo") == str(b) and find("Demo", str(a)) == str(a) and find("Other") is None
    (c / "~Demo.kicad_pro.lck").write_text("{}")
    assert find("Demo") == str(c) and find("Demo", str(a)) == str(c)      # a was closed
    (a / "~Demo.kicad_pro.lck").write_text("{}")
    assert find("Demo", str(a)) == str(a) and find("Demo", str(c)) == str(c)


def test_project_in_the_title_of_kicad():
    for title, name in (("my board \u2014 KiCad 10.0", "my board"), ("a-b \u2014 KiCad", "a-b"),
                        ("x [y] [Lecture seule] \u2014 KiCad 10.0", "x [y]"),
                        ("my board [x/] \u2014 PCB Editor", ""), ("KiCad 10.0", "")):
        assert kicad_env.project_in_title(title) == name
    assert kicad_env.shown_project(None) == ""


@pytest.mark.skipif(sys.platform != "win32", reason="both KiCad have one address: Windows only")
def test_each_kimport_follows_its_own_kicad(monkeypatch, tmp_path):
    """The second KiCad gives the address of the first one, which refuses its token."""
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("KICAD_API_SOCKET", f"ipc://{tmp_path / 'api.sock'}")
    code = ("import ctypes, os, sys; print(os.getpid()); u = ctypes.windll.user32; "
            "u.CreateWindowExW.restype = ctypes.c_void_p; "
            "u.CreateWindowExW(0, 'STATIC', sys.argv[1] + chr(0x2014) + ' KiCad 10.0', 0x10CF0000, "
            "0, 0, 200, 200, None, None, None, None); print('open', flush=True); "
            "sys.stdin.readline()")
    paths, programs = [], []
    try:
        for name in "One", "Two":
            paths.append(tmp_path / name.lower() / f"{name}.kicad_pro")
            paths[-1].parent.mkdir()
            paths[-1].write_text("{}")
            programs.append(subprocess.Popen([sys.executable, "-c", code, f"{name} "], text=True,
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE))
        (tmp_path / "10.0").mkdir()
        (tmp_path / "10.0" / "kicad.json").write_text(
            json.dumps({"system": {"file_history": [*map(str, paths)]}}))
        for program, path in zip(programs, paths):
            pid = int(program.stdout.readline())
            assert program.stdout.readline().strip() == "open"
            assert kicad_api.ask_project_dir(pid=pid) == path.parent
            assert kicad_api.open_project_dir(str(tmp_path), pid) == path.parent
    finally:
        for program in programs:
            program.kill()
            program.communicate()


@pytest.mark.skipif(sys.platform != "win32", reason="windows of a process: Windows only")
def test_a_program_that_goes_on_after_its_window_has_closed():
    code = ("import ctypes, os, sys; print(os.getpid()); u = ctypes.windll.user32; "
            "u.CreateWindowExW.restype = ctypes.c_void_p; "
            "h = ctypes.c_void_p(u.CreateWindowExW(0, 'STATIC', 'Editor', 0x10CF0000, 0, 0, 200, "
            "200, None, None, None, None)); print('open', flush=True); sys.stdin.readline(); "
            "u.DestroyWindow(h); print('closed', flush=True); sys.stdin.readline()")
    program = subprocess.Popen([sys.executable, "-c", code], text=True,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        kicad = KicadProcess(int(program.stdout.readline()))   # a venv has a launcher before it
        for word, shown in (("open", True), ("closed", False)):
            assert program.stdout.readline().strip() == word
            assert kicad.shown() is shown and kicad.running()
            program.stdin.write("\n")
            program.stdin.flush()
        program.wait(10)
        assert not kicad.running()
    finally:
        program.kill()
        program.communicate()
