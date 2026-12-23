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
  change, in `standardize.py` only. Keep unknown elements of KiCad files.
- Nothing is written to a library before "Apply". Back up before changing a file, write
  with `files.atomic_write`.
- Nothing slow in the UI thread, not even in the function that receives a result.
- A button is greyed out exactly when it can do nothing: change it with `theme.set_enabled`,
  in the `update_buttons` of its page.
- Every bug fix comes with a test. Code, comments, texts and docs are in simple English.

## Commands

wxPython comes with KiCad, so make the test environment from KiCad's Python (once):

    & "C:\Program Files\KiCad\10.0\bin\python.exe" -m venv --system-site-packages .venv
    .venv\Scripts\python -m pip install pytest pyflakes

    .venv\Scripts\python -m pytest -q
    .venv\Scripts\python -m pyflakes kimport plugin
    .venv\Scripts\python -m kimport --help

Try it in KiCad (KiCad closed): `tools/install_plugin.py`, see
[doc/development.md](doc/development.md).

## For this task, read these files

| Task | Files | Tests |
| --- | --- | --- |
| Recognise a provider | `kimport/sources.py`, `tests/fixtures.py` | `test_kimport.py` |
| What is read from an archive, how it is linked | `kimport/archive.py`, `importer.py` | `test_kimport.py`, `test_kicadcli.py` |
| Conflicts, removals, Apply | `kimport/review.py`, `importer.py` | `test_review.py` |
| Review page | `plugin/review_page.py`, `kimport/review.py`, `session.py` | `test_session.py`, `test_window.py` |
| Import page, history | `plugin/import_page.py`, `kimport/catalog.py`, `session.py` | `test_session.py` |
| Libraries page, moving or deleting a library | `plugin/libraries_page.py`, `kimport/settings.py`, `library.py`, `profile.py` | `test_settings.py` |
| Settings file | `kimport/config.py` | `test_config.py` |
| Library tables, favourites | `kimport/kicad_tables.py`, `library.py` | `test_kimport.py` |
| Standardize: configurations, values of the rules | `kimport/standard.py`, `config.py`, `session.py`, `plugin/standard_panel.py` | `test_standardize.py`, `test_session.py`, `test_window.py` |
| Standardize: rules | `kimport/standardize.py`, `geometry.py`, `kicad_items.py` | `test_standardize.py` |
| Standardize: 3D model position | `kimport/placement.py`, `step_model.py` | `test_standardize.py` |
| Standardize page | `plugin/standardize_page.py`, `kimport/session.py` | `test_session.py`, `test_window.py` |
| Symbol and footprint contents | `kimport/kicad_items.py`, `sexpr.py` | `test_kimport.py` |
| Conversions and drawings by KiCad | `kimport/kicadcli.py`, `preview.py`, `plugin/drawings.py` | `test_kicadcli.py` |
| Button, start from KiCad, open project | `tools/install_plugin.py`, `plugin/plugin.json`, `plugin/kimport_action.py`, `kimport/kicad_api.py`, `kicad_env.py` | `test_kicad_plugin.py` |
| Look of the window | `plugin/theme.py`, `widgets.py`, `drawings.py` | `test_window.py` |
| Command line | `kimport/cli.py` | `test_config.py`, `test_kimport.py` |
