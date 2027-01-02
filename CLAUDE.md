# kimport

KiCad 10 plugin that imports component archives (.zip: symbol, footprint, 3D model) into
the user's libraries. Core in `kimport/`, window in `plugin/`. Overview:
[doc/architecture.md](doc/architecture.md).

## Rules

- `kimport/` uses the Python standard library only (3.9 or later) and never imports `wx`.
- `plugin/` runs with KiCad's own Python and wxPython. Nothing to install: do not add a
  dependency. KiCad's wxPython lacks some compiled parts (`wx.svg` for example).
- Use KiCad's IPC API only, never the old SWIG `pcbnew` module.
- No import logic in the window or the command line: both go through
  `review.apply_changes`.
- Pages of the window read `Session` and call the window; they never touch each other.
- Never change the position, width or height of a pad, nor which pad number a pin name goes
  with (stacking pins, `[A2,E3,E6]`, is the only exception). The rest of a component may
  change, in `kimport/standard/` only. Keep unknown elements of KiCad files.
- Nothing is written to a library before "Apply". Write inside `library.change(...)`, which
  keeps a version of the library before and after, and with `files.atomic_write`.
- Nothing slow in the UI thread, not even in the function that receives a result.
- A button is greyed out exactly when it can do nothing: change it with `theme.set_enabled`,
  in the `update_buttons` of its page.
- Redraw only what changed: on Windows, a text written again or a rebuilt panel blinks. No
  layout from a size event through `wx.CallAfter`: it froze the window once.
- A part of the window that scrolls is a `ScrolledPage`: `wx.ScrolledWindow` moves under the
  mouse when a button is pressed, and the click is lost.
- Folders of `kimport/`, each one using only those before it: `kicad`, `libraries`,
  `importing`, `search`, `standard`, `app`. Imports are absolute
  (`from kimport.kicad import items`).
- A new, moved or deleted module: update `doc/architecture.md` and the table below in the same
  commit.
- `easyeda2kicad` (AGPL-3.0) is never imported, copied or shipped: `converter.py` runs it as
  another process. kimport goes online only when the user asks, through `kimport/search/web.py`.
- Every bug fix comes with a test. Code, comments, texts and docs are in simple English.

## Commands

wxPython comes with KiCad, so make the test environment from KiCad's Python (once):

    & "C:\Program Files\KiCad\10.0\bin\python.exe" -m venv --system-site-packages .venv
    .venv\Scripts\python -m pip install pytest pyflakes

    .venv\Scripts\python -m pytest -q
    .venv\Scripts\python -m pyflakes kimport plugin tools
    .venv\Scripts\python -m kimport --help

Try it in KiCad (KiCad closed): `tools/install_plugin.py`, see
[doc/development.md](doc/development.md).

## For this task, read these files

| Task | Files | Tests |
| --- | --- | --- |
| Recognise a provider | `kimport/importing/sources.py`, `tests/fixtures.py` | `test_import.py` |
| What is read from an archive, how it is linked | `kimport/importing/archive.py`, `reader.py`, `plan.py` | `test_import.py`, `test_kicadcli.py` |
| 3D models: which one goes with a footprint, `.wrl` | `kimport/importing/reader.py`, `vrml.py` | `test_import.py` |
| Footprint of a symbol, pins without a pad, pads without a pin | `kimport/importing/pinout.py`, `kimport/kicad/pins.py` | `test_pinout.py`, `test_window.py` |
| Conflicts, removals, Apply | `kimport/importing/review.py`, `importer.py` | `test_review.py`, `test_import.py` |
| History: versions, undo, go back | `kimport/libraries/versions.py`, `backups.py`, `library.py`, `kimport/importing/restore.py`, `kimport/app/session.py`, `plugin/window/pages/history_panel.py` | `test_versions.py`, `test_restore.py`, `test_window.py` |
| Review page | `plugin/window/pages/review_page.py`, `kimport/importing/review.py`, `kimport/app/session.py` | `test_session.py`, `test_window.py` |
| Import page, history | `plugin/window/pages/import_page.py`, `kimport/importing/catalog.py`, `kimport/app/session.py`, `archive_list.py` | `test_catalog.py`, `test_session.py`, `test_window.py` |
| Libraries page, moving or deleting a library | `plugin/window/pages/libraries_page.py`, `kimport/app/settings.py`, `kimport/libraries/` | `test_library.py`, `test_settings.py` |
| Detect: libraries the user already has | `kimport/libraries/detect.py`, `kimport/kicad/variables.py`, `tables.py`, `plugin/window/pages/detect_panel.py`, `libraries_page.py` | `test_detect.py`, `test_window.py` |
| Search by part number | `kimport/search/`, `kimport/app/finder.py`, `session.py`, `plugin/window/pages/search_panel.py`, `sources_panel.py`, `plugin/window/controls/button_list.py` | `test_search.py`, `test_window.py` |
| Settings file, libraries of each project | `kimport/app/config.py`, `session.py`, `kimport/kicad/api.py`, `plugin/window/pages/libraries_page.py`, `plugin/window/main_window.py` | `test_config.py`, `test_session.py`, `test_kicad_plugin.py`, `test_window.py` |
| Library tables, favourites | `kimport/kicad/tables.py`, `kimport/libraries/registration.py` | `test_registration.py` |
| Standardize: configurations, values of the rules | `kimport/standard/rules.py`, `kimport/app/config.py`, `session.py`, `plugin/window/pages/standard_panel.py` | `test_standardize.py`, `test_session.py`, `test_window.py` |
| Standardize: rules | `kimport/standard/symbols.py`, `stacking.py`, `footprints.py`, `silkscreen.py`, `outline.py`, `engine.py`, `kimport/kicad/geometry.py`, `items.py` | `test_standardize.py` |
| Standardize: 3D model position | `doc/model-placement.md`, `kimport/standard/model.py`, `placement.py`, `step_model.py` | `test_standardize.py` |
| Standardize page | `plugin/window/pages/standardize_page.py`, `kimport/app/session.py` | `test_session.py`, `test_window.py` |
| Symbol and footprint contents | `kimport/kicad/items.py`, `sexpr.py` | `test_sexpr.py`, `test_import.py` |
| 3D view | `kimport/kicad/scene.py`, `kimport/app/preview.py`, `plugin/window/controls/model_view.py` | `test_scene.py`, `test_kicadcli.py`, `test_window.py` |
| Conversions and drawings by KiCad | `kimport/kicad/kicadcli.py`, `kimport/app/preview.py`, `plugin/window/controls/drawings.py` | `test_kicadcli.py` |
| Button, start from KiCad, open project | `tools/install_plugin.py`, `plugin/plugin.json`, `plugin/kimport_action.py`, `kimport/kicad/api.py`, `env.py` | `test_kicad_plugin.py` |
| Branch and commit in the title of the window | `kimport/checkout.py`, `tools/install_plugin.py`, `plugin/window/main_window.py` | `test_kicad_plugin.py`, `test_window.py` |
| Look of the window | `plugin/window/controls/` | `test_controls.py`, `test_window.py` |
| Promises of the README on the files of the user | "Why an LLM?" in `README.md` | `test_safety.py` |
| Tests run by GitHub, badge | `.github/workflows/tests.yml`, [doc/development.md](doc/development.md) | |
| Pictures and animations of the docs | `tools/make_screenshots.py`, `make_gifs.py`, [doc/development.md](doc/development.md) | |
| Command line | `kimport/cli.py` | `test_config.py`, `test_search.py` |
| Background threads | `plugin/window/worker.py` | `test_controls.py` |
