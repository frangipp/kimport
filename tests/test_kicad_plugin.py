"""What ties kimport to KiCad: the API request and the installed plugin."""

import json
import os
import subprocess
import sys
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
    """KiCad 10.0.7 and later: the folder, even if only the main window is open."""
    message = decode(kicad_api.project_request("secret"))
    command = decode(message[2][0])
    assert command[1] == [b"type.googleapis.com/kiapi.common.commands.ExpandTextVariables"]
    assert decode(command[2][0]) == {1: [b"\x08\x06"], 2: [b"${KIPRJMOD}"], 3: [1]}
    assert kicad_api.expanded_path(_answer(encode({1: "C:/Zoé/Demo"}), {1: 1})) == "C:/Zoé/Demo"
    assert kicad_api.expanded_path(_answer(encode({1: "${KIPRJMOD}"}), {1: 1})) is None   # older
    assert kicad_api.expanded_path(_answer(b"", {1: 1})) is None                      # no project


def test_an_older_kicad_tells_the_project_of_the_board(monkeypatch, tmp_path):
    board = encode({1: kicad_api.DOCTYPE_PCB, 5: encode({1: "Demo", 2: str(tmp_path)})})
    answers = [_answer(encode({1: "${KIPRJMOD}"}), {1: 1}), _answer(encode({1: board}), {1: 1}),
               _answer(b"", {1: 5, 2: "unknown"}), _answer(b"", {1: 5, 2: "no board"})]
    monkeypatch.setattr(kicad_api, "request", lambda *_: answers.pop(0))
    monkeypatch.setenv("KICAD_API_SOCKET", "ipc://x")
    assert kicad_api.ask_project_dir() == tmp_path
    assert kicad_api.ask_project_dir() is None and not answers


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
