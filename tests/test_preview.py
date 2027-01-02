"""3D views: what KiCad is asked for, and when (its answers are made up)."""

import subprocess
import sys
import threading
import time

import pytest

import fixtures as fx
from kimport.app.preview import Previewer
from kimport.importing.importer import Importer
from kimport.kicad import items as ki
from kimport.kicad.kicadcli import KicadCli, KicadCliError
from test_scene import glb


class FakeCli:
    """Counts the conversions. ``gate``: closed, they wait."""
    available = True

    def __init__(self):
        self.models, self.boards, self.gate = [], [], threading.Event()
        self.gate.set()

    def export_glb(self, board, dst, only_models=False):
        (self.models if only_models else self.boards).append(board)
        if only_models:
            assert len(list(board.parent.glob("model.*"))) == 1        # a copy, next to the board
        assert self.gate.wait(10)
        dst.write_bytes(glb([{"mesh": 0}]))
        return dst


@pytest.fixture
def previewer():
    p = Previewer(FakeCli())
    yield p
    p.cli.gate.set()
    p.close()


@pytest.fixture
def plan(lib, dl):
    return Importer(lib, KicadCli(None)).analyze(fx.generic(dl))


def test_a_model_is_converted_only_once(previewer, plan):
    item = next(f for f in plan.footprints if f.model)
    first = previewer.scene(plan, item)
    ki.place_model(item.node, item.model.name, (0, 0, 5), (0, 0, 90))
    moved = previewer.scene(plan, item)
    assert moved.high[1] > first.high[1]
    assert len(previewer.cli.models) == len(previewer.cli.boards) == 1      # the pads are the same
    item.node.append(["fp_line", ["start", "-9", "-9"], ["end", "9", "9"], ["layer", "F.SilkS"]])
    previewer.scene(plan, item)
    assert (len(previewer.cli.models), len(previewer.cli.boards)) == (1, 2)


def test_a_prepared_view_opens_without_kicad(previewer, plan):
    item = next(f for f in plan.footprints if f.model)
    previewer.prepare(plan, item)
    asked = len(previewer.cli.models), len(previewer.cli.boards)
    previewer.scene(plan, item)
    previewer.scene(plan, item, original=True)
    assert (len(previewer.cli.models), len(previewer.cli.boards)) == asked and asked[0] == 1


def test_a_click_waits_for_the_conversion_in_progress(previewer, plan):
    item = next(f for f in plan.footprints if f.model)
    previewer.cli.gate.clear()
    preparing = threading.Thread(target=previewer.prepare, args=(plan, item))
    preparing.start()
    shown = []
    click = threading.Thread(target=lambda: shown.append(previewer.scene(plan, item)))
    click.start()
    end = time.time() + 5
    while not (previewer.cli.models and previewer.cli.boards) and time.time() < end:
        time.sleep(0.01)
    previewer.cli.gate.set()
    preparing.join(10)
    click.join(10)
    assert shown and len(previewer.cli.models) == 1


def test_the_3d_files_of_a_dropped_import_are_deleted(previewer, plan):
    item = next(f for f in plan.footprints if f.model)
    previewer.prepare(plan, item)
    folders = [f.parent for f in previewer.cli.models + previewer.cli.boards]
    assert all(f.is_dir() for f in folders)
    assert not any(list(f.glob("model.*")) for f in folders)       # the copy is not kept
    previewer.forget(plan)
    assert not any(f.exists() for f in folders)


def test_closing_ends_the_conversion_in_progress():
    """Else the window would wait for it, several seconds for a large model."""
    cli, errors = KicadCli(sys.executable), []

    def run():
        try:
            cli._run(["-c", "import time; time.sleep(60)"])
        except (KicadCliError, subprocess.SubprocessError) as e:
            errors.append(e)

    thread = threading.Thread(target=run)
    thread.start()
    end = time.time() + 10
    while not cli._running and time.time() < end:
        time.sleep(0.01)
    cli.stop()
    thread.join(10)
    assert not thread.is_alive() and len(errors) == 1 and not cli._running
    with pytest.raises(KicadCliError):
        cli._run(["-c", "pass"])
