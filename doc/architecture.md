# Architecture

## Tools

| Tool | Used for |
| --- | --- |
| Python ≥ 3.9, standard library only | The core (`kimport/`) |
| wxPython, shipped with KiCad | The plugin window |
| KiCad IPC API | Launching the plugin from the PCB editor |
| `kicad-cli` | Converting legacy and older file formats |
| `kicad-python` (optional) | Finding the open project and `kicad-cli` |
| pytest | Tests |

The plugin installs no dependency. KiCad only shows the button once
`pip install -r requirements.txt` has succeeded in the plugin's environment, so an
empty `requirements.txt` keeps it working offline.

## Structure

```
kimport/              core, independent of the UI
  archive.py          safe extraction, inventory of the files
  sources.py          provider detection
  importer.py         analysis (plan), then import
  library.py          library files, KiCad tables, backups, history
  catalog.py          component list: pending and imported
  kicad_items.py      names, properties and 3D models of symbols and footprints
  sexpr.py            lossless S-expression parser and writer
  kicadcli.py         calls to kicad-cli
  kicad_env.py        KiCad folders, executables and parent process
  config.py           settings
  watcher.py          Downloads folder watcher
  cli.py              command line
plugin/               KiCad plugin
  plugin.json         manifest read by KiCad
  kimport_action.py   entry point
  gui_wx.py           main window
  config_dialog.py    settings window
  ui_common.py        shared controls and dark theme
  worker.py           background tasks
tools/                plugin installation, icon generation
tests/                automated tests
```

The window and the command line both call the core; neither contains import logic.

## How an import works

1. **Extract** the archive into a temporary folder.
2. **Detect** the provider. Each one has weighted clues (archive name, folders, text in
   the files); the best score above a threshold wins, otherwise the source is
   `generic`. This only affects the label, not the import.
3. **Read** the symbols and footprints. Current formats are preferred; legacy `.lib`
   and `.mod` files are converted with `kicad-cli`.
4. **Link** each footprint to its 3D model (path already in the footprint, then same
   name, then the only one left) and each symbol to its footprint.
5. **Compare** with the target library to find duplicates and conflicts.
6. **Write** the result using the chosen conflict policy, and add it to the history.

Steps 1 to 5 produce an `ImportPlan` and leave the library untouched. Step 6 applies
it. Copying a component between libraries builds the same kind of plan from an existing
library.

## Design choices

- **Lossless files.** Numbers stay as text, and unknown elements are kept, so KiCad data
  that kimport does not know about survives a rewrite.
- **Untrusted archives.** Paths leaving the target folder, oversized archives and
  suspicious compression ratios are refused. Nothing in an archive is executed.
- **Safe writes.** Files are written to a temporary file, then renamed, after a backup.
  Deleting a library never touches its root folder, the project or `.kimport`.
- **One task at a time.** Long operations run in order on a single background thread.
  On closing, the current task is given time to finish and the pending ones are dropped.

## KiCad integration

Libraries are registered in `sym-lib-table` and `fp-lib-table`, either the project's
(with `${KIPRJMOD}` paths) or the global ones. They can also be pinned as favourites, in
the project's `.kicad_pro` or in `kicad_common.json`. The original file is copied to
`*.kimport-bak` before it is changed.

KiCad 10 has no API to reload libraries, which is why a project must be reopened to see
a new one.

`catalog.py` also understands history files written in French by versions 0.1 and 0.2.
This is why a few French words remain in that module and its tests.
