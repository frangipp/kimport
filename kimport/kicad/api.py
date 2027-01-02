"""Questions to KiCad's IPC API: which project is open?

KiCad gives the plugin the address of its API (``KICAD_API_SOCKET``) and a token. The
API speaks protobuf messages over the nng "request/reply" protocol. The official client
(``kicad-python``) needs compiled packages that KiCad does not ship; the two requests
used here are short enough to be written by hand, with the standard library only.

Since KiCad 10.0.7, ``ExpandTextVariables`` gives the folder of the project, even if no editor is
open. Before, it gives the name of the project only, and the PCB editor tells the folder with
``GetOpenDocuments``. Without this editor, the folder is found by its name in ``kicad.json``, where
KiCad writes the projects as soon as it opens them. KiCad also leaves the folder in the environment
of the programs it starts (``KIPRJMOD``): see ``launch_project_dir``.

Message layout (``kiapi.common``, KiCad 10)::

    ApiRequest   header=1 {kicad_token=1, client_name=2}  message=2 (Any)
    ApiResponse  header=1  status=2 {status=1, error_message=2}  message=3 (Any)
    Any          type_url=1  value=2
    ExpandTextVariables          document=1 {type=1}  text=2  expand_env_vars=3
    ExpandTextVariablesResponse  text=1
    GetOpenDocuments          type=1
    GetOpenDocumentsResponse  documents=1 {type=1, board_filename=4, project=5 {name=1, path=2}}
"""

from __future__ import annotations

import json
import os
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from kimport.kicad.env import config_dir, shown_project

DOCTYPE_PCB, DOCTYPE_PROJECT = 3, 6
STATUS_OK = 1
CLIENT_NAME = "kimport"
_TYPES = "type.googleapis.com/kiapi.common.commands."
_REQ, _REP = 0x30, 0x31          # nng protocol numbers


class KicadApiError(Exception):
    pass


# ----------------------------------------------------------------- protobuf
def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 0x7F:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def encode(fields: Dict[int, Union[int, str, bytes]]) -> bytes:
    out = b""
    for number, value in fields.items():
        if isinstance(value, int):
            out += _varint(number << 3) + _varint(value)
        else:
            data = value.encode() if isinstance(value, str) else value
            out += _varint(number << 3 | 2) + _varint(len(data)) + data
    return out


def decode(data: bytes) -> Dict[int, List[Union[int, bytes]]]:
    """{field number: values}; nested messages and texts stay as bytes."""
    out: Dict[int, List[Union[int, bytes]]] = {}
    i = 0

    def varint() -> int:
        nonlocal i
        n = shift = 0
        while True:
            if i >= len(data):
                raise KicadApiError("truncated message")
            byte = data[i]
            i += 1
            n |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return n
            shift += 7

    while i < len(data):
        key = varint()
        number, wire = key >> 3, key & 7
        if wire == 0:
            value: Union[int, bytes] = varint()
        elif wire in (1, 2, 5):
            size = {1: 8, 5: 4}.get(wire) or varint()
            value = data[i:i + size]
            if len(value) != size:
                raise KicadApiError("truncated message")
            i += size
        else:
            raise KicadApiError(f"unexpected field type {wire}")
        out.setdefault(number, []).append(value)
    return out


def _sub(message: Dict[int, list], number: int) -> Dict[int, list]:
    values = message.get(number)
    return decode(values[-1]) if values else {}


def _text(message: Dict[int, list], number: int) -> str:
    values = message.get(number)
    return values[-1].decode("utf-8", "replace") if values else ""


def _request(token: str, command: str, content: bytes) -> bytes:
    return encode({1: encode({1: token, 2: CLIENT_NAME}), 2: encode({1: _TYPES + command, 2: content})})


def project_request(token: str) -> bytes:
    """One text for the folder and the name: a folder cannot have a line break."""
    return _request(token, "ExpandTextVariables", encode(
        {1: encode({1: DOCTYPE_PROJECT}), 2: "${KIPRJMOD}\n${PROJECTNAME}", 3: 1}))


def open_documents_request(token: str) -> bytes:
    return _request(token, "GetOpenDocuments", encode({1: DOCTYPE_PCB}))


def _content(response: bytes) -> Dict[int, list]:
    message = decode(response)
    status = _sub(message, 2)
    if status.get(1, [0])[-1] != STATUS_OK:
        raise KicadApiError(_text(status, 2) or "KiCad refused the request")
    return decode(_sub(message, 3).get(2, [b""])[-1])


def project_answer(response: bytes) -> Tuple[str, str]:
    """Answer to ``project_request``: folder and name. A variable that KiCad does not know, or has
    no value for, comes back as it is: the folder before 10.0.7, both without a project."""
    folder, _, name = _text(_content(response), 1).partition("\n")
    return tuple("" if text.startswith("${") else text for text in (folder, name))


def project_path(response: bytes) -> Optional[str]:
    """Answer to ``open_documents_request``: project folder of the first open board."""
    for doc in _content(response).get(1, []):
        path = _text(_sub(decode(doc), 5), 2)
        if path:
            return path
    return None


# ----------------------------------------------------------------- transport (nng, "ipc://")
def _connect(address: str, deadline: float):
    path = address[len("ipc://"):] if address.startswith("ipc://") else address
    if os.name != "nt":
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(max(0.1, deadline - time.monotonic()))
        s.connect(path)
        return s.makefile("rwb", buffering=0)
    while True:
        try:
            return open("\\\\.\\pipe\\" + path, "r+b", buffering=0)
        except FileNotFoundError:
            raise
        except OSError:                   # every pipe instance is busy: try again
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def _read(stream, size: int) -> bytes:
    out = b""
    while len(out) < size:
        chunk = stream.read(size - len(out))
        if not chunk:
            raise KicadApiError("KiCad closed the connection")
        out += chunk
    return out


def request(address: str, payload: bytes, timeout: float) -> bytes:
    with _connect(address, time.monotonic() + timeout) as stream:
        stream.write(b"\0SP\0" + struct.pack(">HH", _REQ, 0))
        hello = _read(stream, 8)
        if hello[:4] != b"\0SP\0" or struct.unpack(">H", hello[4:6])[0] != _REP:
            raise KicadApiError("not a KiCad API socket")
        ident = struct.pack(">I", 0x80000001)
        stream.write(b"\x01" + struct.pack(">Q", len(ident) + len(payload)) + ident + payload)
        kind, size = struct.unpack(">BQ", _read(stream, 9))
        if kind != 1 or not 4 <= size <= 1 << 24:
            raise KicadApiError("unexpected answer")
        return _read(stream, size)[4:]


def from_kicad() -> bool:
    """KiCad launched kimport."""
    return bool(os.environ.get("KICAD_API_SOCKET"))


def launch_project_dir() -> Optional[Path]:
    """Folder of the project that was open in KiCad when it launched the plugin. Nothing is asked
    to KiCad. None outside KiCad, or without a project."""
    folder = os.environ.get("KIPRJMOD") if from_kicad() else ""
    return Path(folder) if folder and os.path.isdir(folder) else None


def ask_project_dir(current: str = "", pid: Optional[int] = None, timeout: float = 3.0
                    ) -> Optional[Path]:
    """Which project is open now in the KiCad that launched kimport (process ``pid``)? None if
    there is no way to know. ``current``: the last answer.

    On Windows, the title of its window comes first: when two KiCad are open, both give the
    address of the first one, which refuses the token of the other. Otherwise KiCad answers from
    its UI thread: a dialog open there makes it wait, on Windows without any limit of time."""
    name = shown_project(pid)
    folder = (recent_project(name, current) if name else None) or _asked(current, timeout)
    return Path(folder) if folder and os.path.isdir(folder) else None


def _asked(current: str, timeout: float) -> Optional[str]:
    address, token = os.environ.get("KICAD_API_SOCKET"), os.environ.get("KICAD_API_TOKEN", "")
    if not address:
        return None

    def ask(message, read, nothing):
        try:
            return read(request(address, message(token), timeout))
        except (KicadApiError, OSError, ValueError, struct.error):
            return nothing                # an older KiCad, or no board open

    folder, name = ask(project_request, project_answer, ("", ""))
    return (folder or ask(open_documents_request, project_path, None)
            or (recent_project(name, current) if name else None))


def recent_project(name: str, current: str = "") -> Optional[str]:
    """Folder of the project of this name that is open: ``current``, or one of the last that KiCad
    has opened. Several may have this name: KiCad puts a lock beside those that are open."""
    paths = [Path(current, f"{name}.kicad_pro")] if current else []
    try:
        system = json.loads((config_dir() / "kicad.json").read_text(encoding="utf-8"))["system"]
        paths += [Path(p) for key in ("open_projects", "file_history")
                  for p in system.get(key) or ()]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass                              # being written: the next time
    named = [p for p in paths if p.stem == name and p.is_file()]
    is_open = [p for p in named if p.with_name(f"~{p.name}.lck").exists()]
    return str((is_open or named)[0].parent) if named else None


def open_project_dir(current: str = "", pid: Optional[int] = None, timeout: float = 3.0
                     ) -> Optional[Path]:
    """Folder of the project open now in the KiCad that launched the plugin. If it is not known
    in time, the one it was launched from. None outside KiCad."""
    if not from_kicad():
        return None
    found: List[Optional[Path]] = []
    # Reading a Windows pipe has no timeout: it is left to a thread.
    thread = threading.Thread(target=lambda: found.append(ask_project_dir(current, pid, timeout)),
                              name="kimport-api", daemon=True)
    thread.start()
    thread.join(timeout)
    return found[0] if found and found[0] else launch_project_dir()
