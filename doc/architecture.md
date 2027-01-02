# Architecture

## Tools

| Tool | Used for |
| --- | --- |
| Python ≥ 3.9, standard library only | The core (`kimport/`) |
| wxPython, shipped with KiCad | The plugin window |
| KiCad IPC API | Launching the plugin from the PCB or schematic editor, finding the open project |
| `kicad-cli` | Converting legacy and older file formats, drawing the previews |
| `easyeda2kicad` | Converting EasyEDA parts; a separate program, downloaded only if the user agrees |
| pytest, GitHub Actions | Tests |

The plugin installs no dependency.

## Structure

```
kimport/     core: everything that reads or writes files, no user interface
plugin/      the window opened by the KiCad button
tools/       plugin installation, icons, pictures of the documentation
tests/       automated tests
.github/     the same tests, run by GitHub at every change
```

The window and the command line both call the core, and both write through the same
function (`review.apply_changes`). Dependencies go one way: `plugin/` uses `kimport/`,
never the opposite.

### Core (`kimport/`)

Each folder is a layer: it uses only those listed before it, and `files.py` (atomic writes,
path comparison, free names). One exception: a library profile takes the name of the default configuration
from `standard/rules.py`, which uses nothing itself. `cli.py`, the command line, is on top.
`checkout.py` uses nothing: it finds the git branch and commit shown in the title of the window.

`kicad/`, the files and programs of KiCad:

| Module | Role | Must not |
| --- | --- | --- |
| `sexpr.py` | Lossless S-expression parser and writer | Interpret or round numbers |
| `items.py` | Names, properties, parents and 3D models of symbols and footprints | Change pads, pins or drawings |
| `pins.py` | Units and pins of a symbol, pad numbers of a pin | Change anything |
| `geometry.py` | Positions and sizes of pads and drawings; outline of the part (`body_box`), without the marks beside it | Change anything |
| `tables.py` | `sym-lib-table`, `fp-lib-table` and favourites | Drop entries it does not know |
| `variables.py` | Path variables of KiCad: where a path of a table or of a footprint leads | Write in the settings of KiCad |
| `scene.py` | 3D view: the small board given to `kicad-cli`, the triangles read from its answer | Change the footprint received |
| `kicadcli.py` | Calls to `kicad-cli`: conversions, drawings, 3D view | Be required: the import works without it, except for legacy formats |
| `api.py` | Which project is open: the one KiCad was on when it launched kimport (`KIPRJMOD`), or the one the running KiCad has now | Change anything in KiCad |
| `env.py` | KiCad folders, executables and parent process | |

`libraries/`, the user's libraries:

| Module | Role | Must not |
| --- | --- | --- |
| `profile.py` | `LibraryProfile`: name, folders, layout of a library; path helpers | Touch files |
| `library.py` | `Library`: symbols, footprints, 3D models, history of the imports, move, delete. `change()`: one version | Decide what to do with a conflict |
| `versions.py` | `Versions`: what the library held after each change, contents kept once, compressed | Write out of `.kimport/versions` |
| `backups.py` | Turns the backups of the former versions of kimport into the start of the history | Change a backup |
| `registration.py` | Puts a library in the tables and favourites of KiCad, or takes it out | Remove an entry that kimport did not make, unless the user renames or deletes that library |
| `detect.py` | Finds the libraries that the user already has, and the settings that fit | Write anything; guess without saying it (`Found.notes`) |

`importing/`, from an archive to a library:

| Module | Role | Must not |
| --- | --- | --- |
| `archive.py` | Safe extraction, inventory of the files | Run or trust anything in an archive |
| `sources.py` | Provider detection (`DETECTORS`); origin written in the archives made by `search/` | Influence what is imported |
| `plan.py` | `ImportPlan`: the items read, their conflicts, the choices made; `ImportResult` | Read or write a library |
| `reader.py` | `read_archive`: an archive becomes an `ImportPlan` | Look at the library |
| `vrml.py` | The scale a VRML model needs in KiCad | Guess the scale of a file that has its own |
| `pinout.py` | Checks the links: symbols without a footprint, pins without a pad, pads without a pin | Block an import; change anything |
| `importer.py` | `Importer`: compares a plan with the library, then writes it | Write while analysing; apply a plan with an open conflict |
| `catalog.py` | History: one row per archive, components of a library, copy plans | Write to a library, except `forget` |
| `review.py` | `ChangeSet` (pending changes), review tree, `apply_changes` | Write outside `apply_changes` |
| `restore.py` | Undo a change, go back to a version: plans and removals | Write to a library |
| `watcher.py` | Finds new archives in the Downloads folder | Import by itself |

`search/`, from a part number to an archive:

| Module | Role | Must not |
| --- | --- | --- |
| `found.py` | `Found`: a result; order of the results; `write_archive` | Write to a library |
| `own.py`, `personal.py`, `kicad_libs.py`, `easyeda.py` | One source each: `search`, then `fetch` | Know the other sources |
| `converter.py` | Downloads `easyeda2kicad` when the user agrees, and runs it as another process | Import its code (AGPL-3.0); run a file whose checksum is not the expected one |
| `sites.py` | Search pages of the sites that need an account | Download from them |
| `web.py` | HTTPS requests, limited in time and size | Be called from the UI thread |

`standard/`, the Standardize step:

| Module | Role | Must not |
| --- | --- | --- |
| `rules.py` | The rules of the Standardize step, their settings, and the built-in configurations | Know what a rule does to a component |
| `engine.py` | `standardize(plan, options)`: applies a configuration to the items of a plan | Change the position or size of a pad, or the pad a pin goes to; write to a library |
| `fixes.py` | A fix, the state kept in the plan, the check of what never changes | Know one rule in particular |
| `symbols.py`, `stacking.py`, `footprints.py` | The rules on symbols, on similar pins, on footprints | Change another item than the one received |
| `model.py` | Puts the 3D model of a footprint in its place | Move a scaled model, or a VRML one |
| `silkscreen.py` | The rule on the silkscreen: the line around the case, the pin 1 mark | Guess pin 1: a doubt leaves the fix unticked |
| `outline.py` | The outline of the case on the fabrication layer, distances to it | Know the silkscreen |
| `drawing.py` | Writes positions, texts and lines | |
| `placement.py` | Finds where a 3D model goes: its contacts must fall on the pads, its pins in the holes. See [Position of the 3D models](model-placement.md) | Move a model that is already well placed |
| `step_model.py` | Reads the corners of the solids of a STEP file | Guess: it gives up on what it does not know |

`app/`, state and settings, shared by the window and the command line:

| Module | Role | Must not |
| --- | --- | --- |
| `config.py` | `Config`: the settings file, its backup and its repair; the libraries of each project | Lose a damaged file (it is set aside), or what another window wrote for another project |
| `settings.py` | `SettingsEdit`: a set of changes to the libraries, checked then applied | Write or move anything before every check has passed |
| `archive_list.py` | Keeps the archives that are in no library yet from one start to the next | Copy or touch the archives |
| `session.py` | `Session`: what the window shows, and the jobs it runs | Import `wx`, ask questions |
| `finder.py` | `Finder`: the search by part number, its results and its jobs | Import `wx`, ask questions |
| `preview.py` | Cached drawings of symbols and footprints, last 3D view | Write in a library |

### Window (`plugin/`)

| Module | Role |
| --- | --- |
| `plugin.json` | Manifest read by KiCad |
| `kimport_action.py` | Entry point |

`window/`:

| Module | Role |
| --- | --- |
| `main_window.py` | `MainFrame`: step band, active library; runs the jobs of the session, asks the questions, tells the pages to redraw |
| `worker.py` | Background threads. A task may have a label (`submit(..., label="Searching EasyEDA…")`): `activity()` lists those still running, for the animated sign. `Collector`: garbage collection in the UI thread only |

`window/pages/`:

| Module | Role |
| --- | --- |
| `libraries_page.py`, `import_page.py`, `standardize_page.py`, `review_page.py` | One step each |
| `search_panel.py` | Results of the search by part number, shown in the Import page |
| `sources_panel.py` | Where to search, and the paths of the libraries, shown over the Import page |
| `detect_panel.py` | Libraries that the user already has, shown over the Libraries page |
| `standard_panel.py` | Settings of a configuration, shown over the Standardize page |
| `history_panel.py` | Versions of the library, shown in the Review page |

`window/controls/`:

| Module | Role |
| --- | --- |
| `theme.py` | Colours, dark mode, icons |
| `cover.py` | What is behind a panel shown over a page |
| `widgets.py` | Shared controls: banner (messages and questions at the top of the window), lists, logs, copyable texts, path fields |
| `drawings.py` | Controls drawn by hand: step band, drop zone, SVG preview, tree icons |
| `model_view.py` | 3D view turned with the mouse, and its window |
| `button_list.py` | List with small buttons at the start of each row |
| `dialogs.py` | Questions asked in several places |
| `activity.py` | `Spinner` (turning ring, `start`/`stop`) and `ActivityIndicator` (spinner and text that follow a function giving the labels of the tasks). The window shows one in the band, fed by `MainFrame.tasks` |
| `sorting.py` | `ColumnSort`: a click on the title of a column sorts a `wx.ListCtrl`, a second click reverses. The page sorts its own objects with `sorter.sort(items, texts)` before filling the list |

A new list sorts by its columns with two lines: `self.sorter = ColumnSort(self.list,
self.refresh)` after its columns, and `items = self.sorter.sort(items, texts)` before filling
it (`first=` skips columns of buttons). A new background task gets a `label`, so the sign in
the band shows it.

A page receives the session and the window. It reads the session, calls the window to
act, and is redrawn by it. Pages do not know each other.

### Tests (`tests/`)

A test file covers a subject, not a module: the table of [CLAUDE.md](../CLAUDE.md) gives the
code and the tests of each task. Shared by all of them:

| Module | Role |
| --- | --- |
| `fixtures.py` | Made-up archives, one per provider, and 3D files |
| `conftest.py` | Folders, libraries and web answers prepared for the tests |
| `test_corpus.py` | Runs on real archives, if there are some in `tests/corpus/` |
| `test_safety.py` | The promises of the README on the files of the user |

### Files written by kimport

| Where | What | Written by |
| --- | --- | --- |
| Folders of a library | Symbols, footprints, 3D models | `library.py` |
| `.kimport/` in the root folder of a library | History of the imports, `versions/`, `backups/`, `trash/` | `library.py`, `versions.py` |
| Library tables and favourites of KiCad | One entry per library | `tables.py`, for `registration.py` |
| Settings folder (`%APPDATA%\kimport` on Windows) | `config.json` and its copy | `config.py` |
| `archives.json` in the settings folder | Paths of the archives that are in no library yet, and what the Import step shows of them | `archive_list.py` |
| `archives/` in the settings folder | Archives made from search results | `found.py` |
| `tools/` in the settings folder | `easyeda2kicad`, if the user agreed | `converter.py` |
| Temporary folders, deleted after use | Extracted archives, conversions, drawings | `reader.py`, `preview.py` |

## How a search works

`app/finder.py` asks every source at the same time, and shows each answer when it comes. The
result chosen by the user is made into a zip archive, with a small file (`kimport-origin.json`)
that gives its source and its part number. From there it is imported like an archive of the
user: no other code writes to a library. A result from another library of the user is copied as
in the Import step.

Everything that depends on the undocumented API of EasyEDA is in `easyeda.py`. To remove this
source, delete that module and `converter.py`, then what uses them: `finder.py`, the line in
`sources_panel.py`, the question in `main_window.py` and the `--converter` option in `cli.py`.

The libraries of KiCad hold more than 20 000 symbols, too many to be parsed. `kicad_libs.py` cuts
the files with regular expressions once, keeps the list until the window closes, and parses only
the symbols that are imported.

A folder of libraries added by the user (`personal.py`) may come from any version of KiCad or from
another program, so its files are parsed. Only those that hold a matching name are, and the result
is kept until the file changes. Each folder is a source of its own: one that is missing does not
hide the others.

## How an import works

1. **Extract** the archive into a temporary folder.
2. **Detect** the provider. Each one has weighted clues (archive name, folders, text in
   the files); the best score above a threshold wins, otherwise the source is
   `generic`. An archive made by the search says itself where it comes from. This only
   affects the label and the part number shown, not what is imported.
3. **Read** the symbols and footprints. Current formats are preferred; legacy `.lib`
   and `.mod` files are converted with `kicad-cli`.
4. **Link** each footprint to its 3D model (path already in the footprint, then same
   name, then the only one left, then a close name) and each symbol to its footprint. STEP
   files first, then VRML ones for the footprints that still have no model.
5. **Compare** with the target library to find duplicates and conflicts. The pins of each
   symbol are compared with the pads of its footprint too (`pinout.py`), each time they are
   shown: the fixes and the choices made for the conflicts change the answer.
6. **Standardize** (always in the window, `--standardize` on the command line): each rule
   gives a fix or nothing. The items are rebuilt from their original state at every
   change, so any fix can be undone; then step 5 is done again. The names chosen by the user
   are given last, and the links between the items follow them. So do the footprint chosen for a
   symbol, and the footprints left out (`engine.link`, `engine.leave_out`).
7. **Write** the result using the chosen conflict policy, and add it to the history.

Steps 1 to 6 produce an `ImportPlan` and leave the library untouched. In the window,
the plan then waits in a `ChangeSet` (`review.py`) with the removals the user marked;
the Review step shows the library as it will be, and the user chooses what to do with
each conflict. Step 7 applies everything at once: removals first, then imports, each
item in conflict following its own choice. Copying a component between libraries builds
the same kind of plan from an existing library.

Undoing a change, or going back to a version (`restore.py`), builds such plans from the history,
one per component, and marks what must be removed. They skip step 6, because a component must come
back as it was. When a change is undone, an item that has changed again since is a conflict like
any other; the rest is replaced without a question, as what is replaced is in the history.

## How the libraries of the user are found

`detect.py` reads the library tables of KiCad, and the tables they include. They give the names
and the paths; `variables.py` tells where the paths lead. In a folder, a symbol file goes with the
footprint folder that has its name, else with the one that its symbols use. The 3D folder is the
one where most footprints find their model, else one with a usual name. The files are searched with
regular expressions, not parsed.

A library found this way keeps what it had: its name in KiCad, spaces included (`kicad_name`), its
entry in the tables, and its way to write the 3D paths (`model_path`, for example `${MYLIBS}/3d`),
which the next imports follow. Adding it changes none of its files: paths that lead nowhere are
corrected only if the user says so. `relink_models` leaves a path that works as it is, except an
absolute one in a library made by kimport.

What does not fit the settings (`LibraryProfile`: one root folder, one name, one symbol file, one
footprint folder, one 3D folder) is listed with the reason.

## How the history works

A version (`versions.py`) is the content of each symbol, footprint and 3D model at that moment. The
contents are compressed files named after their SHA-256 checksum, so the same content is kept once,
whatever the number of versions and libraries. `<library>.jsonl` has one line per version, with only
what differs from the one before. `<library>.index` remembers the content of the files that did not
change, by size and date, so that a large library is not read again.

Everything written inside `with library.change(...)` is one version. Before it, the library is
compared with its last version: what differs was done outside kimport, and is kept as a version of
its own. If that fails, nothing is written.

The window looks at the active library again when the Review step opens and when it becomes active
(`Session.look_job`): first the name, size and date of its files, then their content if one is
different. What was changed outside kimport is then kept as a version (`Session.keep_job`), on the
thread that writes, so never during an "Apply". A part that kimport imported and did not remove, but is not there any more, is found
from the history of the imports (`Entry.removed` in `catalog.py`), so without any version. For the
other components, `Lost` (`review.py`) reads in the versions what went away outside kimport.

The name of the library (in the link of a symbol to its footprint) and the path of its 3D models
are replaced by a mark in the contents: a library that is renamed or moved has not changed.
`relocate` and `relink_models` only write these names and paths, so they make no version, and copy
the files in `backups/` instead. The backups of the versions of kimport before the history are
turned into versions once, when the history starts (`backups.py`).

git was not used: it would have to be installed, its merges cut the files of KiCad by lines, and a
folder of the user may be in a repository already.

## Design choices

- **Lossless files.** Numbers stay as text, and unknown elements are kept, so KiCad data
  that kimport does not know about survives a rewrite.
- **Pads and pins are checked, not trusted to the rules.** They are compared after each
  fix (number, position and size of the pads; name and number of the pins), and a fix that
  changed one is dropped. "Stack similar pins" has its own check: every pad number is still
  there, on a pin of the same name. It uses the notation of KiCad 10, `[1,2,5-7]`, that
  connects one pin to several pads.
- **The place of a 3D model is found from its contacts.** Each way of laying the model on one
  of its faces is tried, with a few moves (centred on the body, on the pads, on the holes). The
  score is the share of the pads that have a contact of the model or a pin in their hole, then
  the distance to the outline that is drawn. From 90 %, the fix is sure if one angle is clearly
  right; under 60 %, nothing is proposed.
- **KiCad builds the 3D view, kimport only shows it.** `kicad-cli` puts the footprint and its model
  on a small board and gives the triangles (GLB file). They are drawn with OpenGL 1.1, called
  through `ctypes`: KiCad's Python has the drawing area (`wx.glcanvas`), not the `OpenGL` package.
  Without OpenGL or `kicad-cli`, a click enlarges the 2D drawing.
- **Configurations are flat.** One value per rule and per setting (`rules.py`), kept in the
  settings file next to the libraries, which only name the one they follow. A missing or
  unusable value is replaced by the one of kimport.
- **Untrusted archives.** Paths leaving the target folder, oversized archives and
  suspicious compression ratios are refused. Nothing in an archive is executed.
- **The converter stays outside.** `easyeda2kicad` is under the AGPL-3.0 licence and kimport under
  the MIT one. So it is never shipped, imported or copied: it runs as another process, and only
  the version whose checksum is written in `converter.py`.
- **The internet only when asked.** Only a search, or an import of its results, goes online, and
  every request of kimport goes through `search/web.py`. The converter makes its own, to
  EasyEDA. The sites that need an account are opened in the browser: kimport never signs in, nor
  reads their pages.
- **Safe writes.** Files are written to a temporary file, then renamed, after
  the current content was kept in the history.
  Deleting a library never touches its root folder, the project or `.kimport`.
- **No broken library.** KiCad refuses a whole symbol library if the parent of a derived
  symbol is missing, so a parent still in use is not removed.
- **One task at a time.** Long operations run in order on a single background thread.
  On closing, the current task is given time to finish and the pending ones are dropped.
  Drawings, searches and the fixes ticked by the user have their own threads, so they never
  wait behind an import.
- **Objects of the window die in the UI thread.** Python may run its garbage collector in any
  thread, and wxWidgets crashes if a bitmap or an OpenGL context is destroyed outside the UI
  thread. So `Collector` turns the automatic collection off and does it from a timer, and
  the 3D window gives its context back when it closes.
- **The window stays free.** A result coming from the background redraws the page in front
  only. `engine.compute` works on copies, in the background; `engine.commit` puts
  the result in the plan, in the UI thread. "Apply" waits for the last result.
- **What is on screen is drawn once.** Windows shows a text that is written again, or a panel
  that is rebuilt, as a blink. So `Banner` and the Review page change only what is different,
  and a banner is shown or hidden in one drawing with the page below it.
- **Nothing written without a review.** The window never writes to a library before
  "Apply" in the Review step (settings are written by "Save" in the Libraries step).

## KiCad integration

KiCad knows two types of plugins. For a `python` plugin it prepares a Python environment
and runs `pip` at each start, before the button appears. For an `exec` plugin
the button is there at once. So on Windows `tools/install_plugin.py` writes a small
launcher, `kimport.cmd`, which starts `kimport_action.py` with KiCad's own Python, and
installs the plugin as `exec`. The `plugin.json` of the repository keeps the `python`
type, for the other systems.

KiCad gives the plugin the address of its API in the environment, and the folder of its project
(`KIPRJMOD`), which kimport opens at start. KiCad does not tell when another project is opened:
`MainFrame.watch_project` asks it every two seconds, in a thread of its own, one question at a time,
because a dialog open in KiCad delays the answer. `kicad/api.py` sends the requests without the
`kicad-python` package: a text to expand, `${KIPRJMOD}`. Before 10.0.7, KiCad only expands the name
of the project: the folder comes from the open board, else from the list of the last projects in
`kicad.json`, which KiCad writes as soon as it opens one.

On Windows, two KiCad open at the same time give the same address, which only reaches the first one:
it refuses the token of the other. So there, kimport first reads the variable `KIPRJMOD` in the
process of its own KiCad, which KiCad changes each time it opens a project (`env.project_of`).

Each project has its own libraries in `config.json`: `project_dir`, `libraries` and `active` are those
of the open project, `projects` holds the others. Two windows can be open on two projects, so
`Config.save` reads the file again and keeps what the other window wrote.

Libraries are registered in `sym-lib-table` and `fp-lib-table`, either the project's
(with `${KIPRJMOD}` paths) or the global ones. They can also be pinned as favourites, in
the project's `.kicad_pro` or in `kicad_common.json`. The original file is copied to
`*.kimport-bak` before it is changed.

KiCad 10 has no API to reload libraries, which is why a project must be reopened to see
a new one.

`catalog.py` also understands history files written in French by versions 0.1 and 0.2.
This is why a few French words remain in that module and its tests.
