# Usage

## The window

kimport works in a single window. The band at the top lists the steps in the order
they are used; click any of them to open it, or use the **Next** button of a step. A
small badge on a step counts what waits there (new archives, imports being prepared,
pending changes); `⚠` on Review counts the conflicts without a choice, and `!` on
Libraries means that no library is set up yet. While kimport works in the background
(analysing, searching, drawing, writing), a small turning sign next to the band says what it
is doing; its tooltip lists every task.

Click the title of a column to sort a list by it, from the smallest; click again for the
largest first. Numbers inside the texts are compared as numbers (`R2` before `R10`), and empty
cells always go last. The search results come best match first until a title is clicked. The library chosen on the right of the
band (**Active library**) receives the imports and is the one shown in the Review
step. Each step has its own log under its buttons.

Messages and questions appear under the band, one at a time: the note about restarting KiCad
waits while a question is open, then comes back until you click **OK**. A greyed out button
has nothing to do for now.

1. **Libraries**: the KiCad project, the libraries and their folder layout, and how
   each one is added to KiCad. Changes are written by **Save**; leaving the step with
   unsaved changes asks whether to save them. A message at the top tells when KiCad must be
   restarted to see the change.
   - **New**, **Duplicate** and **Delete** manage the libraries, chosen in the list next
     to them. Each project [has its own](#projects). The project is the only absolute path
     shown: the others are written from it, `${KIPRJMOD}/...`.
   - **Detect…** finds the libraries you already have, see
     [below](#libraries-you-already-have).
   - **Layout** says how the files are arranged in the root folder: **Side by side**, **By
     type** (`symbols`, `footprints` and `3dmodels`, like the packages of KiCad) or **One folder
     per library**. **Custom** shows the path of each part (`{name}` stands for the library
     name). The tree below shows the result, folders first.
   - **Add to KiCad** (on by default) registers the library in the **Local (project)**
     tables (the default) or the **Global** ones. **Favorite** (on by default) pins it at
     the top of KiCad's library lists.
   - **Delete** asks whether to remove the library from the settings only, or to move its
     files to `.kimport/trash/` too, when you click **Save**. A folder used by another
     library is kept.

   ![The Libraries step](images/kimport_libraries.png)
2. **Import**: drop `.zip` archives or component folders on the dashed area or on the
   list, or click the dashed area to choose archives. The list keeps one row per
   archive, with every library that holds it. Select rows and click **Import
   selected** (or double-click a row): kimport prepares them and opens the Standardize
   step. **Forget selected** (or Del) removes rows from the list (the files stay in the
   libraries). Both buttons are greyed out while no row is selected. A component can also be
   found by its part number, see [Search by part number](#search-by-part-number).

   The list is kept when you close kimport, with the archives that are not imported yet. Only
   their path is kept: if you move or delete a file, its row says at the next start that the
   archive is no longer there.
3. **Standardize**: the pending imports, before and after, with one line per fix. Untick
   a fix to leave that point as it came. The fixes in yellow are not sure: check them,
   then tick them. The position of a 3D model is ticked already: untick it if it is wrong.
   In the list, a component is red when its pins do not match the pads, and yellow when it
   has something to check. Below the drawings come, in this order, the pins that do not match
   the pads (in red), what to check, then the main changes; the others are listed on request. One line
   stands for all the footprints that get the same fix. The names of the symbol, footprint and 3D model can be changed above the
   drawings. **Settings…** shows the configuration that the library follows. Click a
   drawing to enlarge it, or the one of the 3D model to see it [in 3D](#3d-view). See [Standardization](#standardization).
4. **Review**: the active library as it will be once the changes are applied.
   - Components are grouped: symbol, footprint, 3D model. A small hollow circle marks
     the ones added outside kimport; the kimport icon marks the imported ones; a blue
     `+` marks a pending import.
   - Colours and labels say what will happen: new (green), replaced (orange),
     removed (red), conflict (yellow).
   - The totals at the top count the changes. The filter field and the **Show** list
     narrow the tree (pending changes, conflicts, imported with kimport, added outside
     kimport).
   - Select a component to see a small drawing of its symbol and footprint (needs
     `kicad-cli`), choose what to do for each conflict, or remove it.
   - For each item in conflict, choose **Replace the existing one**, **Keep both
     (rename the new one)** or **Keep the existing one**. **Resolve all conflicts** gives
     the same choice to all of them at once. **Cancel this import** (or right-click)
     takes a pending import out.
   - **Remove selected** (or Del) marks whole components; untick on the right the
     symbol, footprint or 3D model to keep. A 3D model still used by a footprint is
     kept, and so is a symbol from which another one is derived.
   - **Apply** writes the changes of the active library: removals first, then imports.
     It is greyed out while a conflict has no choice. **Discard changes** drops them
     without writing anything. Changes waiting for another library are named at the
     top: choose that library in the band to review them.
   - **History…** shows every change of the library, undoes one or goes back to a version, see
     [History of a library](#history-of-a-library).

Closing the window while a task is running, or with changes not applied, asks first. The archives
of these changes are still in the Import step the next time, ready to be imported again. When
KiCad closes, kimport closes too, without asking: on Windows its window goes away with the last
one of KiCad. The task in progress always finishes before the program ends, even with the window
gone, so no library is left half-written; the tasks still waiting are cancelled.

## History of a library

Each **Apply** makes one version of the library, a little like a commit in git, with nothing to
install. **History…**, in the Review step, lists the versions of the active library, the last one
first. Select one to see what it added, changed or removed, with a drawing before and after.

- **Undo this change** puts back what this version changed: a removed component comes back, a
  replaced one takes its former content, an added one is removed. The changes made later on other
  items stay. Select some items in the list under the versions to undo only these.
- **Go back to this version** makes the whole library as it was then.

Both only prepare pending changes: check them, then click **Apply**. This makes a new version, so
it can be undone too, and no later version is lost. What comes back does not go through the
Standardize step.

If an item changed again after the change that you undo, it is a conflict: replace it, keep both,
or keep the existing one. An item that was added, then changed, is not removed: kimport tells you.

**Changes made outside kimport**, a symbol edited or drawn in KiCad for example, are found by
comparing the active library with its last version, when you come back to the window, when you open
the Review step, and at **Apply**. They become a version of their own at once. What you did while
kimport was closed, or without coming back to it, is a single version. The Review step tells what
was found.

A component that lost its symbol, its footprint or its 3D model is marked **incomplete** in the
Review step, whether it was imported with kimport or not. One that was removed whole is shown as
**removed outside kimport** until the next **Apply**. For a component imported with kimport, this
works even if the part was removed before the history began: then no version has it, and its archive
must be imported again.

The history starts the first time kimport looks at the library. It is written in the `.kimport`
folder: the components do not change before **Apply**. The backups made by the former versions of
kimport are read then, and become its first versions. It follows a library that is renamed or
moved.

Each content is kept once, compressed, and a symbol is kept without the rest of its file: the
history usually takes less room than the library itself. Its size is written above the list, and in the Libraries step beside
the size of the library.
**Delete older versions…** forgets what comes before the selected version, for ever.

## Projects

kimport opens on the project that is open in KiCad, and shows the libraries of this project only.
Each project has its own list:

- A project that kimport has never seen has no library, not even the global ones. Add those you want
  with **Detect…**, or make a new one.
- To work in another project, start kimport from it, or choose its folder in the Libraries step: its
  libraries come back at once. If something is not saved or not applied yet, kimport asks first.
- If you open another project in KiCad while kimport is open, a message at the top of kimport offers to
  switch to it. **Stay here** keeps the current one, until KiCad changes again. Before KiCad 10.0.7, the message only
  comes once the PCB editor is open.
- Started without KiCad, kimport opens the last project.
- If you move a project to another folder, it is a new one for kimport: **Detect…** finds its
  libraries again. Their history is not lost, it is in the folder of each library.

The libraries set up with kimport 0.10.7 or before belong to the project that was set then. If some of them
are for another project, take them out with **Delete**, then **Remove from settings**: their files stay.

## Libraries you already have

**Detect…**, in the Libraries step, opens a small page with the libraries found in the tables of the
KiCad project and in the global ones. **Search a folder…** looks in a folder instead, with its
sub-folders, for libraries that are not in KiCad yet.

![Libraries found in a folder](images/kimport_detect.png)

Tick the ones you want, then **Add**: kimport fills in the name, the folders, the 3D folder and the
KiCad table. Look at the result, change it if needed, then click **Save**.

- Adding a library changes none of its files, and its entry in KiCad stays as you wrote it. Only a
  part that is missing is made, for example a 3D folder.
- The next imports write the 3D paths like the library does, for example with your own variable:
  `${MYLIBS}/3d/part.step`.
- **To check** tells what was not clear. If footprints do not find their 3D model from this project
  but the library has it, kimport asks at **Save** whether to correct their paths.
- The libraries that come with KiCad or its package manager are not listed: an update would replace
  them.

kimport cannot use these for now, and says why in the list:

- symbols and footprints that have different names in KiCad;
- several symbol files that share one footprint folder;
- a library with one file per symbol (`.kicad_symdir`), or a database.

Except for a database, they can still be [searched](#sources-of-the-search), and their components
copied.

## Search by part number

Type a part number (or a part of it) in the Import step. Dashes and capital letters do not
matter. The results take the place of the archives:

| Found in | Import |
| --- | --- |
| Your libraries | Copied into the active library, if it is in another one |
| Your [other libraries](#sources-of-the-search) | One click. The symbol, its footprint and its 3D model, wherever they are in the folder |
| The libraries of KiCad | One click. The symbol, its footprint if KiCad gives one, and the 3D model if it is installed |
| EasyEDA / LCSC | One click. The first time, kimport asks to download `easyeda2kicad`, the program that converts these parts |
| SnapMagic, Ultra Librarian, SamacSys, Mouser | A button opens the search of the site in the browser, because an account is needed. Download the KiCad files there: kimport watches the Downloads folder and adds the archive to the list |

Each row starts with two small buttons:

- **+** adds the component to the list of archives, without leaving the results: useful to take
  several components. A green tick shows the ones that are there already.
- **↗** opens the source: the page of the part at LCSC, or the folder of the library.

A button that can do nothing is grey: **+** for a component that is in one of your libraries
already, for example.

![Results of a search](images/kimport_search.png)

The exact part number comes first, then the ones that start like it, with at most 50 results for
each source. The log says where kimport is still searching, and how many results each source
gave.

**Import** (or a double-click) opens the Standardize step, then nothing is written before
"Apply", as for any archive. **Datasheet** opens the datasheet, when the source gives its
address. The buttons of the web sites look for the selected result, or for the text you typed if
none is selected. They also turn on **Watch the Downloads folder**.

The archives made from the results, and `easyeda2kicad`, are next to the settings
(`%APPDATA%\kimport\archives` and `tools`).

### Sources of the search

**Sources…**, beside **Search**, opens a small page over the Import step. A tick switches a
source on or off, and each path can be copied; **Show** opens it in the file explorer. kimport
remembers your choice. The search is done again when you close the page (**Close**, Escape, or a
click beside it).

![Where to search](images/kimport_sources.png)

- **Your libraries**, the ones of the Libraries step, are always searched.
- **KiCad libraries** shows where the symbols, footprints and 3D models of KiCad are.
- **EasyEDA / LCSC** is the only one online.
- **Other libraries** are libraries that kimport does not manage: your global libraries, or the
  ones of a team on a shared drive. To add some, write or paste the full path at the bottom of the
  page, then press Enter. To change a path, edit it in the list. **Remove** forgets it, its files
  are not touched.

Give the folder that holds everything (`.kicad_sym` files, `.pretty` folders, 3D models): its
sub-folders are searched too, except the hidden ones. Under each path, kimport writes what it
found there, or why it cannot search. You can also give one `.kicad_sym` file: then only its
symbols are searched, with the footprints beside it. kimport only reads these libraries. To use a
component, import it into the active library.

In such a folder, the footprint of a symbol is the one with the same name. If several folders
have one, the folder that the symbol names is used; if there is none, kimport tells you to choose
the footprint in the schematic. A symbol can also use a footprint of KiCad. Libraries in the
older `.lib` format are not searched.

### Conditions of EasyEDA

- **What is sent.** A search sends the part number to easyeda.com, and an import asks it for the
  files of that part. Switch **EasyEDA / LCSC** off with the **Sources…** button to search only
  on your computer.
- **The converter.** `easyeda2kicad` is a separate program, under the AGPL-3.0 licence. kimport
  downloads it once from PyPI, when you agree, and checks that it is the expected file.
- **The right to use the models.** EasyEDA asks to be named as the source of its library; kimport
  writes it in the notes of the import. Its [terms](https://easyeda.com/page/legal) allow the
  documents of its services for personal and noncommercial purposes, unless something else is
  written in them. They do not name the symbols, footprints and 3D models. For a product that
  you sell, ask EasyEDA first.
- **No guarantee.** The models are not verified by the manufacturers: compare the pins and the
  pads with the datasheet. The search uses an address that EasyEDA does not document, so it may
  stop working without notice.

## Standardization

Each library follows a **configuration**: the rules that are on, and their values. Two are
built in:

- **kimport**, the default: the [KiCad Library Convention](https://klc.kicad.org/), with
  longer pins, less rounded pads and a solder mask expansion;
- **KLC strict**: the values of the convention only.

**Settings…** opens the configuration of the active library over the page. **Duplicate** makes
your own from the current one: its changes are saved and applied to the pending imports at
once. Several libraries can follow the same configuration.

![Settings of a configuration](images/kimport_settings.png)

| Rule | What it does | kimport | KLC strict |
| --- | --- | --- | --- |
| Name and value | The symbol takes the manufacturer's part number as its name and value | | |
| Fields | Keeps only the standard fields. An empty description or datasheet is filled in from the others. Option: keep the order references (manufacturer, part numbers) | not kept | not kept |
| Reference prefix | `IC` becomes `U`, `P` becomes `J`… | | |
| Pin length | Same length for every pin. The body stays in place | 5.08 mm (200 mils) | 2.54 mm, and 1.27 mm more for each character of the pin number after the second one |
| Stack similar pins | Several `VSS` pins (or `VSS_1`, `VSS_2`…) become one, see below | named `VSS[4]`, number hidden | named `VSS`, number visible |
| Text size and position | Reference and value above the body | 1.27 mm | 1.27 mm |
| Body | One outline, background colour | 0.254 mm | 0.254 mm |
| Arrows over the pins | Removes the arrows Ultra Librarian draws on the pins | | |
| Rounded pads | Rectangular pads become rounded rectangles of the same size. Other shapes stay as they are | 12.5 % of the short side, 0.25 mm at most | 25 %, 0.25 mm at most |
| Solder mask expansion | The opening is larger than the pad on each side. A pad with a negative value, or more than 0.2 mm, keeps its own. A warning tells when less than 0.1 mm of solder mask is left between two pads | 0.05 mm | value of the board |
| Courtyard | Rectangle around the pads and the body. A mark drawn beside the part (pin 1 dot, `+` sign) does not count. Margin: normal, connector or crystal, BGA, very small part | 0.25, 0.5, 1, 0.15 mm | same |
| Silkscreen (experimental) | Off until you turn it on. Draws the line around the case again, from the fabrication layer, away from the pads, and marks pin 1, see below | triangle of 0.4 mm, line of 0.1 mm, 0.2 mm from the pads | same |
| Line widths | Silkscreen, fabrication layer, courtyard. Filled drawings and dots stay as they are | 0.12, 0.1, 0.05 mm | same |
| Texts | Reference above the part, value under it, copy of the reference on the fabrication layer | 1 mm, 0.15 mm thick | same |
| 3D model position | Turns and moves the model so that its contacts are on the pads and its pins in the holes. Only when the current position is wrong | | |

The position, width and height of the pads never change, nor does the pad each pin goes to: a
fix that would do so is dropped.

**Stack similar pins.** One pin stays, with all the pad numbers: `[A2,E3,E6]`. KiCad 10
connects it to each of these pads. The others are removed. Its name tells how many pads it
stands for, `GND[5]`; its number is hidden with a text size of 0. With KLC strict, the name
stays `GND` and the number is visible. Grounds and supplies are ticked for you. Other names
(`OUT_1` and `OUT_2`, for example) may be two different signals: check the datasheet, then
tick them. Pins marked as not connected are never stacked. The place of the removed pins stays
empty.

**Silkscreen.** This rule is experimental, so it is off in both built-in configurations. To use
it, open **Settings…**, click **Duplicate**, then tick **Silkscreen (experimental)**.

The case drawn on the fabrication layer gives the line. It stops near the pads. The other
drawings of the silkscreen are removed, a `+` sign for example; the texts stay. In
**Settings…**, choose how pin 1 is marked:

| Pin 1 mark | What is drawn |
| --- | --- |
| Triangle | The outline of a triangle beside the pad. It has a right angle, which points to the centre of the footprint, and two equal sides, parallel to the sides of the pad. The size is the length of these two sides |
| Dot | A filled dot. The size is its diameter |
| Uneven line | No mark: the line itself is longer, or open, on the side of pin 1 |
| None | Only the line around the case |

The mark stays inside the courtyard, so the part takes no more room on the board. When a triangle
or a dot does not fit there, the uneven line is used instead. When that is not possible either (a
very small part, most of the time), a triangle is drawn just outside the courtyard, and the fix
says so.

A diode is marked on its cathode, a polarised capacitor on its `+` side. Resistors and other parts
without a direction have no mark. The fix is not ticked for you when kimport is not sure of the
pad: the cathode is not pad 1, for example, or the archive had its mark near another pad. Without
an outline of the case on the fabrication layer, the silkscreen stays as it came.

**Names.** Type a new name above the drawings, then press Enter. The links follow: the symbol
keeps its footprint, and the footprint its 3D model. With several symbols or footprints in one
import, a small list chooses which one is shown. A name that another item of the same import has is
refused. A name that the library has already is a conflict, to resolve in the Review step.

**3D model position.** Works for surface mount parts, through-hole parts, and parts with both.
The fix is always ticked. It is in yellow when kimport is not sure: look at the model, and untick
the fix if the place of the archive was better. The reasons are:

- "several angles fit: check where pin 1 is": the pins also go in the other way round, and
  neither the model nor the drawing of the footprint tells which way is right. Compare the
  model with the pin 1 mark or the + sign, from above or in the [3D view](#3d-view).
- Less than 90 % of the pads have a contact or a pin.
- "only the height looks wrong: check it": the pins are in the right holes, but the part is
  above or below the board.

"Not checked" means that no place was found, for example a connector sunk in a cutout of the
board, or the model of another part: the model stays as it was in the archive. A VRML model, or
one with a scale in the footprint, is never checked. How it works, and its limits:
[Position of the 3D models](model-placement.md).

A component already in the library is not changed, unless you import it again.

## Several footprints for one symbol

Some archives give several footprints for one symbol. Ultra Librarian, for example, gives the same
case with three sizes of pads: `X-L` (smaller, for dense boards), `X`, and `X-M` (larger, easier
to solder by hand). The Standardize step then has a **Footprints** part, on the right of the fixes:

- **uses**: the footprint that KiCad gives to the symbol. It is always imported. kimport takes the
  one that the symbol names, or else the only one whose name looks like the symbol. If it cannot
  tell, the component is marked `⚠ footprint to choose` until you choose;
- **Import too**: the others are imported as well, unless you untick them. Any imported footprint
  can be chosen later in KiCad.

The drawings show the footprint of the symbol first; the list next to its name shows the others. A
3D model shared by several footprints is written once.

## Pins and pads

KiCad links a pin to a pad by its number alone. kimport compares them as soon as an archive is
added, and tells **in red** what does not match: in the log of the Import step, before the fixes in
the Standardize step, and in the Review step, where the component is marked `✗ pins do not match`.
It means that the footprint is not reliable as it is: compare it with the datasheet, and correct it
by hand in KiCad.

- **a pin without a pad**, or whose pad is a hole without copper: the signal would go nowhere on
  the board. It is almost always an error in the archive, or the wrong footprint;
- **a pad without a pin**: a contact that the symbol forgot, but also one that is not used (NC),
  or a tab that only holds the part. Check in the datasheet.

The import stays possible. If you keep the existing footprint or symbol in a
conflict, that one is compared. Nothing is said about what is normal: several pads with the same
number, pads without a number, holes without copper, vias under a thermal pad, pins of the type
"no connect", and mounting tabs with a name such as `MP` or `SH1` when the pins only have
numbers. A symbol whose footprint is not in the archive cannot be checked.

## Command line

The core runs without KiCad (Python 3.9 or later, no dependency). Run it from the
repository folder:

```
python -m kimport setup --project "C:\path\MyProject" --root "C:\path\Libraries" --name MyLib
python -m kimport import LIB_TPS62130RGTR.zip
python -m kimport search TPS62130
python -m kimport search TPS62130 --get C43590 --converter
```

| Command | Purpose |
| --- | --- |
| `setup` | Create or edit a library and register it in KiCad. `--project` opens [another project](#projects) |
| `libs` / `use NAME` | List the libraries of the project / choose the active one |
| `detect ZIP...` | Analyse archives without writing anything |
| `import ZIP...` | Import archives into the active library (`--lib` for another one) |
| `search REF` | Find a component by its part number. `--get ID` imports the result with this identifier (first column), `--converter` agrees to download `easyeda2kicad`, `--offline` leaves EasyEDA out |
| `sources` | Where the search looks: `--add PATH`, `--remove PATH`, `--on` or `--off` with `kicad`, `easyeda` or a path |
| `list` / `history` | Imported components / history of a library |
| `copy REF --to LIB` | Add an imported component to another library |
| `remove REF` | Remove a component from a library |
| `relink [--all]` | Correct the 3D paths that lead nowhere, e.g. after moving the project |
| `watch` | Watch the Downloads folder and import new archives |

`import --standardize` applies the sure fixes of the configuration of the library.
`python -m kimport COMMAND --help` lists the options of a command. `import` and
`watch` accept `--dry-run`.

## Conflicts

A component identical to the one in the library is skipped. If it differs, the window
asks, in the Review step, what to do with each item in conflict. On the command line
the policy (`--policy`) decides for all of them:

- `replace`: the new version takes over, the old one stays in the history;
- `rename`: both are kept, the new one with a suffix (`_1`);
- `skip`: the library is left as it is.

## Files written

Characters that KiCad does not accept in a library name, such as spaces, become `_`.

Default layout of a library. It can be edited, with `{name}` standing for the library
name:

```
<root>/
  MyLib.kicad_sym     all the symbols
  MyLib.pretty/       one .kicad_mod file per footprint
  MyLib.3dshapes/     3D models (STEP, or VRML if there is no STEP)
  .kimport/           history, versions/ and trash/
```

Up to version 0.10.7, the 3D folder of a new library was `MyLib3D`. These libraries keep it, and
their layout is shown as **Custom**. To change it, choose **Side by side**, then **Save**: kimport
moves the files and corrects the library. In a board made before, update the footprints from the library
(**Tools > Update Footprints from Library**, with the 3D models), or their 3D models are not found.

Deleting a library together with its files moves them to `.kimport/trash/`. `versions/` holds the
[history of the library](#history-of-a-library). `backups/` holds the copies made by the former
versions of kimport, and those made when a library is moved or its project changes. kimport never
empties `trash/` nor `backups/`: do it by hand when you no longer need them.

The settings are stored in `%APPDATA%\kimport\config.json`, with a copy of the previous
version in `config.json.bak`. If the file is damaged, it is set aside as
`config.damaged-<date>.json`, the copy is used, and kimport tells you. The archives of the Import
step that are in no library yet are listed beside it, in `archives.json`.

## 3D models

Each footprint takes the model that its file names, else the one of the same name, else the
only one left, else one with a close name. The variants of a footprint (`X`, `X-L`, `X-M`) share
the same model. In the Review step, a component tells when a model was not linked or is empty.

In your library, the name of a STEP file always ends with `.step`, even if the archive had
`.stp` or `.STEP`. The files that are already in the library keep their name, because your
boards may use them.

STEP is preferred. A VRML model (`.wrl`) is used only when there is no STEP: KiCad shows it in
3D, but leaves it out when you export the board to STEP. Some of these files are written in
metres, and KiCad would draw them as a dot: the footprint then gets the right scale.

### 3D view

In the Standardize step, click the drawing of the 3D model, before or after the fixes: a window
shows the model on a small board, with the pads and the silkscreen of the footprint. Drag to
turn, drag with the right button to move, use the wheel to zoom, double click to reset the view. The
buttons give the usual views, and **2D drawing** the drawing from above.
**Orthographic** removes the perspective, to compare sizes and alignments; the choice is kept
until kimport closes.

KiCad prepares the view (`kicad-cli` is needed): about a second, up to ten for a very detailed model.
A VRML model cannot be shown, because KiCad does not convert it. The texts of the footprint are
left out, and the board is thinner than a real one under a small surface-mount part.

### Paths

Footprints store the path of their 3D model relative to the KiCad project folder, for
example `../Libraries/MyLib.3dshapes/part.step`. It stays valid as long as the project and the
libraries keep the same relative position. If they are on different Windows drives, the
path is absolute.

A library used by two projects at different places can only have paths that are right for one of
them, unless they use a variable of KiCad: see [above](#libraries-you-already-have).

## Troubleshooting

**The button does not appear in the PCB editor**

- Check in **Preferences > Plugins** that the API is enabled and that kimport is listed
  without an error.
- Close KiCad and run `tools/install_plugin.py` again, for example after moving or
  updating KiCad: the plugin starts with the Python of the KiCad it was installed for.

**A new library does not appear in KiCad**

KiCad reads the project tables when the project is opened: close and reopen it. Until
then, do not confirm KiCad's *Manage Libraries* dialogs, because KiCad would write its
old list back.

**An imported component does not appear**

Reopen the symbol or footprint editor, or restart KiCad.

**The search finds nothing in EasyEDA / LCSC, or shows `⚠`**

- The log gives the reason after `⚠`. *Cannot be reached*: check the internet connection, or the
  firewall and the proxy of your company. *Its API may have changed*: look for a new version of
  kimport. The other sources still work.
- Only part numbers are searched, not descriptions. Try the start of the part number, without
  the letters for the packaging, or the LCSC number (`C43590`).

**The search does not show the KiCad libraries**

Check that they are ticked: **Sources…** button.
kimport finds them next to `kicad-cli`. If they are in another folder, give it in the
`KICAD10_SYMBOL_DIR`, `KICAD10_FOOTPRINT_DIR` and `KICAD10_3DMODEL_DIR` environment variables.
A component without its 3D model means that the 3D models were not installed with KiCad.
