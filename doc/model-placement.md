# Position of the 3D models

How the rule "3D model position" of the Standardize step finds the place of a model: surface
mount, through-hole, or both in the same part. The code is in `kimport/standard/`:
`step_model.py` reads the corners of the solids in the STEP file, `placement.py` finds the
place, `model.py` turns it into a fix.

## The idea

A pin goes through the board only where there is a hole. So the board is as high in the model
as it can be, with everything below it inside a hole. What touches the board at that height
must fall on a pad. Without holes, the board is at the lowest point of the model: surface
mount parts need nothing special.

## Steps

`check(solids, pads, body, current)` in `placement.py`:

1. **Measure the current place.** It is kept when it serves as many pads as the best one found.
2. **Try the 24 ways to lay a box**, by quarter turns. For each one, try a few moves: the
   current one, the middle of the case or of the whole model on the outline of the fabrication
   layer, the middle of the lowest points on the middle of the pads, then of the holes.
3. **Find the height of the board** (`_Pads.fit`). Points are read from the lowest up. The
   first one that is not over a hole is at the level of the board.
4. **Centre the pins** in their holes, if the result is as good.
5. **Read again with the drill instead of the copper** (`tight`), so that the shoulders of the
   pins of a TO-220 rest on the board. This is kept if every pin still goes in.
6. **Compare**, in this order: share of the pads that have a contact or a pin, share of the
   holes that have a pin, share of the contacts that fall on a pad, pins thinner than the
   drill, distance to the outline of the fabrication layer.

## What the user sees

| Result | In the list of fixes |
| --- | --- |
| The current place is good, even if the pins hold the part above the board | A line says so, nothing to do |
| One place serves at least 90 % of the pads | Fix, ticked |
| Several angles fit, and no mark on the model shows pin 1 | Fix, not ticked: "check where pin 1 is" |
| The pins are in the holes at the wrong height | Fix, not ticked: "only the height looks wrong" |
| Pins in every hole, or at least 60 % of the pads, but less than 90 % | Fix, not ticked |
| Anything else | "not checked", the model stays where it is |

If the angle of the archive is among those that fit, it is kept without a question.
A part with holes but no pin in them needs 90 % of the pads instead of 60 %.

## Values

At the top of `placement.py`, in millimetres:

| Name | Value | Meaning |
| --- | --- | --- |
| `CONTACT` | 0.03 | Height above the board that still touches it |
| `REACH` | 0.05 | A contact this far outside a pad still counts |
| `FLOATING` | 0.05 | Height error worth correcting |
| `PIN` | 0.3 | A pin goes at least this far below the board |
| `VIA` | 0.35 | A smaller hole is a via: no pin goes through it. Some USB-C connectors have pins in holes of 0.4 mm |
| `SAME` | 0.5 | Two places this close to the outline are as good |
| `GOOD`, `POOR` | 90 %, 60 % | Share of the pads to tick a fix, and to propose one |

## Results

Measured with version 0.9.6 and this method, on real parts:

| Parts | Result |
| --- | --- |
| 86 through-hole and mixed models from the archives of suppliers | 33 already good, 19 corrected and ticked, 25 to confirm, 9 not checked |
| 206 official KiCad models, turned and moved at random | 148 found again (within 0.35 mm), 24 at another height, 19 turned round, 5 wrong, 10 not checked |
| 257 surface mount models | Same result as before, except one spacer that is now right |

"Another height" is mostly parts that KiCad holds above the board. Of the 206, the 5 wrong ones
and 10 of those turned round were ticked: look at the result before "Apply".

## Known limits

- **Direction of a symmetric part.** Pins alone do not tell it. `XT60-M` is proposed the wrong
  way round (not ticked): the cut corners of its silkscreen would tell, but they are not read.
- **Connectors sunk in a cutout of the board** (`2340901-1`, `USB4520`, `PTS847`): the part goes
  below the board without a hole. Nothing is proposed.
- **Flanges and screws under the board** are taken for the bottom of the case: 5 connectors of
  KiCad end up 1.5 to 3 mm too high.
- **Height of a part already in its holes.** For the terminal block `LIB_282837-2`, the height
  proposed is wrong (not ticked).
- **Models without pins**, or with pins that do not match the holes: not checked.
- Only quarter turns are tried, and scaled or VRML models are not checked.

### Before merging with version 0.10.2 or later

This method is on the branch `feature/through-hole-3d-placement` only. Since 0.10.2 the outline
no longer includes the pin 1 mark, which changes the first moves tried. Joined to it, the method
gives two wrong places, both ticked:

- `PCIe_BaseFoot`: upside down;
- `PTS847`: a sunk button, laid on top of the board.

It also changes which side is proposed for some symmetric parts (`A4988` becomes wrong), still
not ticked. Version 0.10.3 counts the middle of a contact larger than its pad: `_Pads.fit` must
do the same, and `test_contacts_larger_than_the_pads` checks it.
