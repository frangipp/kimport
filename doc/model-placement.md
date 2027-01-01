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

`check(solids, pads, body, current, drawn)` in `placement.py`:

1. **Measure the current place.** It is kept when it serves as many pads as the best one found.
2. **Try the 24 ways to lay a box**, by quarter turns. For each one, try a few moves: the
   current one, the middle of the case or of the whole model on the outline of the fabrication
   layer, the middle of the lowest points on the middle of the pads, of the holes, then of the
   holes without copper (pegs).
3. **Find the height of the board** (`_Pads.fit`). Points are read from the lowest up. The
   first one that is not over a hole is at the level of the board.
4. **Count the pads that are touched.** The leads and the tab of a part are not all at the same
   height: what is up to 0.12 mm above the board (`NEAR`) touches it too. When a contact is
   larger than its pad, its middle counts (`_larger`).
5. **Centre the pins** in their holes, if the result is as good.
6. **Read again with the drill instead of the copper** (`tight`), so that the shoulders of the
   pins of a TO-220 rest on the board. This is kept if every pin still goes in.
7. **Compare**, in this order: share of the pads that have a contact or a pin, share of the
   holes that have a pin, pins thinner than the drill, distance to the outline of the
   fabrication layer, share of the contacts that fall on a pad. A solid that touches several
   pads is the case, not a lead: the pads that only it touches count for half.
8. **Choose among the angles that fit as well** (`_choose`). The first of these that tells:
   the origin of the model stays where it is; every angle gives the same view; the corners drawn
   on the footprint (`F.Fab`, `F.SilkS`) are those of the model; a mark on the model is near
   pin 1. Otherwise the user decides.

## What the user sees

The fix is always ticked (`State.ticked`). One that is not sure is in yellow, and so is the
component in the list: the user looks at it, and unticks it if it is wrong.

| Result | In the list of fixes |
| --- | --- |
| The current place is good, even if the pins hold the part above the board | A line says so, nothing to do |
| One place serves at least 90 % of the pads | Fix, sure |
| Several angles fit, and nothing tells which one (step 8) | Fix, in yellow: "check where pin 1 is" |
| The pins are in the holes at the wrong height | Fix, in yellow: "only the height looks wrong" |
| Pins in every hole, or at least 60 % of the pads, but less than 90 % | Fix, in yellow |
| Anything else | "not checked", the model stays where it is |

If the angle of the archive is among those that fit, it is kept without a question.
A part with holes but no pin in them needs 90 % of the pads instead of 60 %.

## Values

At the top of `placement.py`, in millimetres:

| Name | Value | Meaning |
| --- | --- | --- |
| `CONTACT` | 0.03 | Height above the board that still touches it |
| `NEAR` | 0.12 | The same, for the leads that are higher than the lowest one |
| `REACH` | 0.05 | A contact this far outside a pad still counts |
| `FLOATING` | 0.05 | Height error worth correcting |
| `PIN` | 0.3 | A pin goes at least this far below the board |
| `VIA` | 0.35 | A smaller hole is a via: no pin goes through it. Some USB-C connectors have pins in holes of 0.4 mm |
| `SAME` | 0.5 | Two places this close to the outline are as good (a tenth of its length for a small part) |
| `KEPT` | 0.05 | An origin that moved less than this is the same |
| `EQUAL` | 20 % | Two shares of contacts on a pad this close are as good |
| `CLEARER` | 10 % | How many more corners of the drawing the right angle must have |
| `LARGER` | 2 | A contact up to this many times its pad may be the one of the pad |
| `GOOD`, `POOR` | 90 %, 60 % | Share of the pads to tick a fix, and to propose one |

## Results

344 footprints from the archives of suppliers: 188 already good, 79 corrected and sure, 63 to
confirm, 14 not checked. The corrections were looked at in 3D, for one footprint per archive.

379 official KiCad models (206 with pins, 173 surface mount), put in a wrong place on purpose:

| | Only turned | Turned and moved |
| --- | --- | --- |
| Found again (within 0.35 mm) | 312 | 299 |
| Another height | 33 | 28 |
| Turned round | 1 | 24 |
| Wrong | 11 | 16 |
| Wrong place not seen | 11 | 0 |
| Not checked | 11 | 12 |

"Another height" is mostly parts that KiCad holds above the board. Among those turned round or
wrong, 3 and 8 were sure, so not in yellow: look at the result before "Apply".

## Mistakes that were corrected

- **A part laid on its side** (`MC7812ACD2TR4G`, a D2PAK). Its tab is 0.05 mm lower than its
  leads. Only the tab counted as a contact, 1 pad of 3. On its side, the model touched the 3
  pads by chance, and won. Now the leads count (`NEAR`), and the outline is compared for surface
  mount parts too.
- **The case taken for the leads** (`SIHFR120`, `BAT54WS`, `1N5819HW`). The pads go under the
  case: on its side or upside down, the case touched them all.
- **A part read twice.** Some STEP files list the shape of a part a second time, outside of the
  assembly. `step_model.py` drew it at the wrong place, and 22 footprints could not be checked.

## Known limits

- **Direction of a symmetric part.** Pins alone do not tell it, and the drawing of the footprint
  does not always help: the fix is then in yellow.
- **Connectors sunk in a cutout of the board** (`2340901-1`, `USB4520`): the part goes below the
  board without a hole. Nothing is proposed.
- **Flanges and screws under the board** are taken for the bottom of the case: 5 connectors of
  KiCad end up 1.5 to 3 mm too high.
- **Leads and tab more than 0.12 mm apart in height**: the higher ones do not count. For
  `SIHFR120` (0.25 mm), 2 pads of 3 are touched, and the place of the archive is kept.
- **Height of a part already in its holes.** For the terminal block `LIB_282837-2`, the height
  proposed is wrong (in yellow).
- **Models without pins**, or with pins that do not match the holes: not checked.
- Only quarter turns are tried, and scaled or VRML models are not checked.
