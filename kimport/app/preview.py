"""Small drawings of symbols and footprints, made by ``kicad-cli`` (SVG), and the 3D view of a
footprint with its model (GLB).

Items already in a library are drawn from the library files. Items of a staged
import are not written yet: they are drawn from a temporary copy of the plan.
Drawings are cached until the file they come from changes.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from kimport.importing.plan import FootprintItem, ImportPlan
from kimport.kicad import items as ki
from kimport.kicad.kicadcli import KicadCli
from kimport.kicad.scene import (Matrix, Scene, board_around, board_edge, board_of_model,
                                 model_place, read_glb, together)
from kimport.kicad.sexpr import Node, dumps
from kimport.libraries.library import Library
from kimport.libraries.versions import Tree, Versions
from kimport.standard import engine as standardize
from kimport.standard.model import position_of


_SVG = re.compile(rb"<svg\b[^>]*>", re.S)
_VIEW = re.compile(rb'viewBox="\s*([-\d.]+)[\s,]+([-\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)')


def side_by_side(drawings: List[bytes]) -> bytes:
    """One drawing with every unit of a symbol, in as many rows as makes it about one and a
    half times wider than high, like the place it is shown in."""
    units = []
    for data in drawings:
        head, view = _SVG.search(data), _VIEW.search(data)
        if head is None or view is None:
            return drawings[0]
        units.append((data[head.end():data.rindex(b"</svg>")], *map(float, view.groups())))
    if len(units) < 2:
        return drawings[0]
    gap = 0.05 * max(u[4] for u in units)

    def layout(columns: int):
        places, y, width = [], 0.0, 0.0
        for i in range(0, len(units), columns):
            x, row = 0.0, units[i:i + columns]
            for _, _, _, w, h in row:
                places.append((x, y))
                x += w + gap
            width, y = max(width, x - gap), y + max(u[4] for u in row) + gap
        return width, y - gap, places

    width, height, places = min((layout(n) for n in range(1, len(units) + 1)),
                                key=lambda r: max(r[0] / 1.5, r[1]))
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.4f}mm" '
           f'height="{height:.4f}mm" viewBox="0 0 {width:.4f} {height:.4f}">'.encode()]
    for (body, x0, y0, _, _), (x, y) in zip(units, places):
        out += [f'<g transform="translate({x - x0:.4f} {y - y0:.4f})">'.encode(), body, b"</g>"]
    return b"\n".join(out + [b"</svg>\n"])


class Previewer:
    def __init__(self, cli: KicadCli):
        self.cli = cli
        self._tmp = tempfile.TemporaryDirectory(prefix="kimport_preview_")
        self._cache: Dict[Tuple, bytes] = {}
        self._staged: Dict[Tuple, Tuple[Path, Path]] = {}   # plan -> (.kicad_sym, .pretty)
        self._scene: Optional[Tuple[Tuple, Scene]] = None   # only the last one: they are large
        self._glb: Dict[Tuple, Path] = {}          # plan, 3D file, board -> file made by KiCad
        self._glb_locks: Dict[Tuple, threading.Lock] = {}
        self._count = 0
        self._lock = threading.Lock()
        self._files_lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.cli.available

    def _out_dir(self) -> Path:
        with self._lock:
            self._count += 1
            return Path(self._tmp.name) / f"out{self._count}"

    def _draw(self, kind: str, library: Path, name: str) -> bytes:
        return side_by_side([f.read_bytes() for f in
                             self.cli.export_svg(kind, library, name, self._out_dir())])

    def library_item(self, lib: Library, kind: str, name: str) -> bytes:
        """SVG of a symbol or footprint stored in ``lib``."""
        src = lib.sym_file if kind == "symbol" else lib.fp_dir / f"{name}.kicad_mod"
        key = (kind, str(src), name, src.stat().st_mtime_ns)
        if key not in self._cache:
            self._cache[key] = self._draw(kind, lib.sym_file if kind == "symbol" else lib.fp_dir,
                                          name)
        return self._cache[key]

    def staged_item(self, plan: ImportPlan, kind: str, name: str,
                    original: bool = False) -> bytes:
        """SVG of a symbol or footprint of a plan (not written yet). ``original``: as it was
        in the archive, under the name it had there."""
        # The fixes of the Standardize step change the items: one drawing per state.
        revision = 0 if original or plan.standard is None else plan.standard.revision
        key = ("staged", id(plan), kind, name, revision, original)
        if key not in self._cache:
            with self._files_lock:         # several drawings are made at the same time
                sym_file, pretty = self._plan_files(plan, revision, original)
            self._cache[key] = self._draw(kind, sym_file if kind == "symbol" else pretty, name)
        return self._cache[key]

    def version_item(self, versions: Versions, tree: Tree, kind: str, name: str
                     ) -> Optional[bytes]:
        """SVG of a symbol or footprint as it was in a version of a library (``tree``). None if
        it was not there."""
        todo: List[Tuple[str, Node]] = []          # a symbol with the ones it derives from
        wanted: Optional[str] = name
        while wanted is not None and (kind, wanted) in tree and all(n != wanted for n, _ in todo):
            node = versions.node(kind, tree[kind, wanted])
            todo.insert(0, (wanted, node))
            wanted = ki.symbol_extends(node) if kind == "symbol" else None
        if not todo:
            return None
        key = ("version", kind, name, *(tree[kind, n] for n, _ in todo))
        if key not in self._cache:
            base = self._out_dir()
            base.mkdir(parents=True)
            if kind == "symbol":
                lib = ki.new_symbol_lib()
                lib.extend(node for _, node in todo)
                src = base / "version.kicad_sym"
                src.write_text(dumps(lib), encoding="utf-8")
            else:
                src = base / "version.pretty"
                src.mkdir()
                (src / f"{name}.kicad_mod").write_text(dumps(todo[0][1]), encoding="utf-8")
            self._cache[key] = self._draw(kind, src, name)
        return self._cache[key]

    def scene(self, plan: ImportPlan, item: FootprintItem, original: bool = False) -> Scene:
        """The 3D model of a footprint of a plan, on a board with its pads. ``original``: where
        it was in the archive."""
        board, model, place = self._boards(plan, item, original)
        key = (id(plan), dumps(board), dumps(model), place)
        last = self._scene
        if last is not None and last[0] == key:
            return last[1]
        with ThreadPoolExecutor(1) as other:       # both at the same time
            reading = other.submit(self._convert, plan, model, item.model)
            pads = self._convert(plan, board)
            shape = reading.result()
        scene = together(read_glb(pads.read_bytes()), read_glb(shape.read_bytes(), place))
        scene.meshes.append(board_edge(board))
        self._scene = (key, scene)
        return scene

    def prepare(self, plan: ImportPlan, item: FootprintItem) -> None:
        """Have KiCad make now what ``scene`` needs, before and after the fixes: it takes
        several seconds for a large model."""
        for original in (False, True):
            board, model, _ = self._boards(plan, item, original)
            self._convert(plan, model, item.model)
            self._convert(plan, board)

    @staticmethod
    def _boards(plan: ImportPlan, item: FootprintItem, original: bool) -> Tuple[Node, Node, Matrix]:
        """What KiCad converts: the board with the pads, the model alone. Then the place of the
        model on the board."""
        assert item.model is not None
        node = standardize.original(plan, item)[1] if original else item.node
        board = board_around(node)
        return (board, board_of_model(node, "${KIPRJMOD}/model" + item.model.suffix),
                model_place(position_of(node).matrix, board))

    def _convert(self, plan: ImportPlan, board: Node, model: Optional[Path] = None) -> Path:
        """The GLB file of a board, or only of its 3D file ``model``, made once. Asked again
        meanwhile, it is waited for."""
        text = dumps(board)
        key = (id(plan), model, text)
        with self._lock:
            lock = self._glb_locks.setdefault(key, threading.Lock())
        with lock:
            if key not in self._glb:
                folder = self._out_dir()
                folder.mkdir(parents=True)
                try:
                    file = folder / "view.kicad_pcb"
                    file.write_text(text, encoding="utf-8")
                    # KiCad reads a copy: the files of the plan can be deleted meanwhile, and
                    # Windows refuses to delete a file in use.
                    copied = shutil.copyfile(model, folder / f"model{model.suffix}") if model else None
                    self._glb[key] = self.cli.export_glb(file, folder / "view.glb",
                                                         only_models=model is not None)
                    if copied:
                        copied.unlink()
                except BaseException:
                    shutil.rmtree(folder, ignore_errors=True)
                    raise
            return self._glb[key]

    def _plan_files(self, plan: ImportPlan, revision: int, original: bool) -> Tuple[Path, Path]:
        key = (id(plan), revision, original)
        if key not in self._staged:
            def content(item):
                return standardize.original(plan, item) if original else (item.name, item.node)

            base = self._out_dir()
            pretty = base / "staged.pretty"
            pretty.mkdir(parents=True, exist_ok=True)
            lib = ki.new_symbol_lib()
            ki.set_lib_version(lib, plan.symbol_lib_version)
            lib.extend(content(s)[1] for s in plan.symbols)
            sym_file = base / "staged.kicad_sym"
            sym_file.write_text(dumps(lib), encoding="utf-8")
            for f in plan.footprints:
                name, node = content(f)
                (pretty / f"{name}.kicad_mod").write_text(dumps(node), encoding="utf-8")
            self._staged[key] = (sym_file, pretty)
        return self._staged[key]

    def forget(self, plan: Optional[ImportPlan] = None) -> None:
        """Drop the cached drawings (of one plan, or all)."""
        if plan is None or self._scene is not None and self._scene[0][0] == id(plan):
            self._scene = None
        for key in [k for k in list(self._glb) if plan is None or k[0] == id(plan)]:
            shutil.rmtree(self._glb.pop(key).parent, ignore_errors=True)
            self._glb_locks.pop(key, None)
        if plan is None:
            self._cache.clear()
            self._staged.clear()
            return
        self._staged = {k: v for k, v in self._staged.items() if k[0] != id(plan)}
        self._cache = {k: v for k, v in self._cache.items()
                       if not (k[0] == "staged" and k[1] == id(plan))}

    def stop(self) -> None:
        """End the drawings in progress: nobody will see them."""
        self.cli.stop()

    def close(self) -> None:
        self._cache.clear()
        self._scene = None
        self._tmp.cleanup()
