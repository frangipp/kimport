"""Puts the 3D model of a footprint in its place, with ``placement.py``."""

from __future__ import annotations

from typing import Optional

from kimport.importing.plan import FootprintItem, ImportPlan
from kimport.kicad import geometry as geo
from kimport.kicad import items as ki
from kimport.kicad.sexpr import Node, find
from kimport.standard import placement
from kimport.standard.fixes import Fix, State
from kimport.standard.step_model import StepError, read_solids


def shape_of(plan: ImportPlan, item: FootprintItem):
    """Solids of the 3D file of a footprint, read once. None if there is no file, or if it
    cannot be read (the reason is then in the notes of the plan)."""
    if item.model is None:
        return None
    state = plan.standard = plan.standard or State()
    if id(item) not in state.solids:
        try:
            state.solids[id(item)] = read_solids(item.model)
        except (StepError, OSError, ValueError, IndexError, KeyError, TypeError,
                RecursionError) as e:
            state.solids[id(item)] = str(e) or type(e).__name__
    shape = state.solids[id(item)]
    return None if isinstance(shape, str) else shape


def placement_of(fp: Node) -> Optional[placement.Placement]:
    """How the footprint places its first 3D model. None if the model is scaled."""
    return None if ki.is_scaled(fp) else position_of(fp)


def position_of(fp: Node) -> placement.Placement:
    """The same, whatever the scale."""
    models = ki.footprint_models(fp)
    if not models:
        return placement.Placement()

    def triple(name, missing):
        n = geo.numbers(find(find(models[0], name) or [], "xyz"))
        return tuple(n) if len(n) == 3 else missing

    inches = triple("at", (0.0, 0.0, 0.0))         # old format
    offset = triple("offset", tuple(round(v * 25.4, 4) for v in inches))
    return placement.Placement(offset, triple("rotate", (0.0, 0.0, 0.0)))


def place_model(plan: ImportPlan, state: State, options, item: FootprintItem, name: str,
                 fp: Node) -> Node:
    if item.model is None or not options["model"]:
        return fp
    if item.model.suffix.lower() == ".wrl":
        state.notes.append(f"{item.model.name}: position not checked (VRML model)")
        return fp
    solids = shape_of(plan, item)
    if solids is None:
        state.notes.append(f"{item.model.name}: position not checked "
                           f"({state.solids[id(item)]})")
        return fp
    current = placement_of(fp)
    if current is None:
        state.notes.append(f"{item.model.name}: position not checked (the model is scaled)")
        return fp
    if id(item) not in state.verdicts:         # slow: the pads and the model never change
        _, came = state.originals[id(item)]    # the silkscreen may have been drawn again since
        drawn = [p for layer in ("F.Fab", "F.SilkS") for shape in geo.shapes(came, layer)
                 for p in geo.points_of(shape)]
        state.verdicts[id(item)] = placement.check(
            solids, geo.pads(fp), geo.body_box(fp), current, drawn)
    verdict = state.verdicts[id(item)]
    if verdict.placement is None:
        state.notes.append(f"{item.model.name}: " + (
            verdict.note
            or f"well placed, {verdict.current:.0%} of the pads have a contact or a pin"))
        return fp
    fix = Fix("model", "model", name,
              f"{verdict.placement} (pads with a contact or a pin: {verdict.current:.0%} → "
              f"{verdict.best:.0%})", verdict.sure, note=verdict.note)
    state.fixes.append(fix)
    if state.ticked(fix):
        fix.applied = True
        ki.place_model(fp, item.model.name, verdict.placement.offset, verdict.placement.rotate)
    return fp
