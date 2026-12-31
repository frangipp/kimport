"""Configurations of the Standardize step: which rules are on, and with which values.

A configuration is a flat dictionary, ``{"lines": True, "silk_line": 0.12, …}``: one entry per
rule (on or off) and per setting. Two are built in and cannot be changed:

* ``kimport``: the values kimport recommends. What a configuration does not say has its value;
* ``KLC strict``: the KiCad Library Convention (https://klc.kicad.org).

The others belong to the user. They are saved in the settings file, and each library names the
configuration it follows. The code of the rules is in ``symbols.py``, ``stacking.py``,
``footprints.py`` and ``model.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Mapping, Tuple, Union

Value = Union[bool, float, str]
Values = Dict[str, Value]

KIMPORT, KLC = "kimport", "KLC strict"
MERGE = "merge_pins"
KEEP_REFERENCES = "keep_references"
# How the silkscreen shows pin 1.
TRIANGLE, DOT, UNEVEN, NO_MARK = "triangle", "dot", "uneven", "none"


@dataclass(frozen=True)
class Setting:
    """One value of a rule. A ``bool`` default makes a check box, a number makes a field, and
    a text makes a list of ``choices``: what is saved, and what is shown."""
    id: str
    label: str
    default: Value
    klc: Value
    low: float = 0.0
    high: float = 0.0
    unit: str = "mm"
    help: str = ""
    choices: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Rule:
    id: str
    kind: str                    # symbol | footprint | model
    label: str
    help: str
    settings: Tuple[Setting, ...] = ()
    major: bool = False          # its fixes are always shown, not only on request
    experimental: bool = False   # off until the user turns it on


RULES = (
    Rule("name", "symbol", "Name and value",
         "The symbol takes the manufacturer's part number as its name and value", major=True),
    Rule("fields", "symbol", "Fields",
         "Keep the standard fields only, hidden and at the origin; fill in an empty "
         "description or datasheet from the other fields", (
             Setting(KEEP_REFERENCES, "Keep the order references", False, False,
                     help="Keep the manufacturer, its part number and the distributor part "
                          "numbers, under uniform names. The convention does not allow them."),)),
    Rule("prefix", "symbol", "Reference prefix", "U for a circuit, J for a connector…"),
    Rule("pins", "symbol", "Pin length", "Same length for every pin. The body does not move.", (
        Setting("pin_length", "Length", 5.08, 2.54, 1.27, 12.7, help="5.08 mm is 200 mils"),
        Setting("pin_length_auto", "Longer for long numbers", False, True,
                help="KLC S4.1: 1.27 mm more for each character after the second one, up to "
                     "7.62 mm"))),
    Rule(MERGE, "symbol", "Stack similar pins",
         "Several GND pins become one pin with all their numbers, [A2,E3,E6]: KiCad 10 connects "
         "it to every pad. The other pins are removed.", (
             Setting("stack_count", "Count the pads in the name, GND[5]", True, False,
                     help="The official KiCad libraries keep the name alone, GND"),
             Setting("stack_hide", "Hide the numbers of the pin", True, False,
                     help="Text size of 0: the pads stay connected")), major=True),
    Rule("text", "symbol", "Text size and position", "Reference and value above the body", (
        Setting("text_size", "Size", 1.27, 1.27, 0.5, 5),
        Setting("pin_name_offset", "Pin name offset", 0.508, 0.508, 0, 5))),
    Rule("body", "symbol", "Body", "One outline, filled with the background colour", (
        Setting("body_line", "Line", 0.254, 0.254, 0, 2),)),
    Rule("arrows", "symbol", "Arrows over the pins",
         "Remove the small arrows some providers draw on the pins"),
    Rule("round_pads", "footprint", "Rounded pads",
         "Rectangular pads get rounded corners. Their size and position stay the same.", (
             Setting("pad_ratio", "Radius, share of the short side", 12.5, 25, 0, 50, "%"),
             Setting("pad_radius", "Longest radius", 0.25, 0.25, 0, 5))),
    Rule("mask", "footprint", "Solder mask expansion",
         "How much larger than the pad the opening in the solder mask is, on each side", (
             Setting("mask_margin", "Expansion", 0.05, 0, 0, 0.5,
                     help="0: the value of the board"),)),
    Rule("courtyard", "footprint", "Courtyard", "Rectangle around the pads and the body", (
        Setting("courtyard_margin", "Margin", 0.25, 0.25, 0, 5),
        Setting("courtyard_connector", "Margin, connector or crystal", 0.5, 0.5, 0, 5),
        Setting("courtyard_bga", "Margin, BGA", 1, 1, 0, 5),
        Setting("courtyard_small", "Margin, very small part", 0.15, 0.15, 0, 5))),
    Rule("silkscreen", "footprint", "Silkscreen",
         "One line around the case, taken from the fabrication layer, and a mark for pin 1 "
         "inside the courtyard. Other drawings of the silkscreen are removed, its texts stay.", (
             Setting("silk_mark", "Pin 1 mark", TRIANGLE, TRIANGLE,
                     help="When there is no room for the triangle or the dot inside the "
                          "courtyard, the line itself is uneven on the side of pin 1",
                     choices=((TRIANGLE, "Triangle"), (DOT, "Dot"), (UNEVEN, "Uneven line"),
                              (NO_MARK, "None"))),
             Setting("silk_mark_size", "Mark size", 0.4, 0.4, 0.2, 2,
                     help="The two equal sides of the triangle, or the diameter of the dot"),
             Setting("silk_mark_line", "Line of the triangle", 0.1, 0.1, 0.05, 0.5),
             Setting("silk_clear", "Distance to the pads", 0.2, 0.2, 0, 2,
                     help="Down to the width of the line where there is not enough room")),
         major=True, experimental=True),
    Rule("lines", "footprint", "Line widths", "Width of the drawings, on each layer", (
        Setting("silk_line", "Silkscreen", 0.12, 0.12, 0.05, 1),
        Setting("fab_line", "Fabrication", 0.1, 0.1, 0.01, 1),
        Setting("courtyard_line", "Courtyard", 0.05, 0.05, 0.01, 1))),
    Rule("fp_text", "footprint", "Texts",
         "Reference above the part, value under it, and a copy of the reference on the "
         "fabrication layer", (
             Setting("fp_text_size", "Size", 1, 1, 0.2, 5),
             Setting("fp_text_line", "Thickness", 0.15, 0.15, 0.02, 1))),
    Rule("model", "model", "3D model position",
         "Lay the model on the board, its contacts on the pads", major=True),
)
BY_ID = {r.id: r for r in RULES}
SETTINGS = {s.id: s for r in RULES for s in r.settings}

BUILT_IN: Dict[str, Values] = {
    KIMPORT: {**{r.id: not r.experimental for r in RULES},
              **{i: s.default for i, s in SETTINGS.items()}},
    KLC: {**{r.id: not r.experimental for r in RULES},
          **{i: s.klc for i, s in SETTINGS.items()}},
}


def clean(values: Mapping[str, object]) -> Values:
    """Every rule and setting, with a value that can be used: what is missing, unknown or
    out of range (settings edited by hand) is replaced."""
    out = dict(BUILT_IN[KIMPORT])
    if not isinstance(values, Mapping):
        return out
    for key, default in out.items():
        value = values.get(key, default)
        if isinstance(default, bool):
            out[key] = bool(value)
        elif isinstance(default, str):
            if value in (c for c, _ in SETTINGS[key].choices):
                out[key] = value
        elif isinstance(value, (int, float)) and value == value and not isinstance(value, bool):
            s = SETTINGS[key]
            out[key] = min(max(float(value), s.low), s.high)   # not a number: low
    return out


def free_name(wanted: str, taken: Iterable[str]) -> str:
    """``wanted``, or ``wanted 2``, ``wanted 3``… Letter case does not count."""
    used = {t.lower() for t in taken}
    name, i = wanted, 2
    while name.lower() in used:
        name, i = f"{wanted} {i}", i + 1
    return name
