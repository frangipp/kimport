# Development

## Running the tests

The tests of the window need wxPython, which comes with KiCad. On Windows, make the test
environment from KiCad's Python:

```powershell
& "C:\Program Files\KiCad\10.0\bin\python.exe" -m venv --system-site-packages .venv
.venv\Scripts\python -m pip install pytest pyflakes
.venv\Scripts\python -m pytest
```

Without KiCad, `pip install -e ".[dev]"` then `python -m pytest` runs the tests of the core.

The tests build small synthetic archives that mimic each provider (`tests/fixtures.py`)
and work in temporary folders, so your KiCad settings are not touched. Tests that need
wxPython or `kicad-cli` are skipped if they are not installed.

To test real archives, put them in `tests/corpus/<source>/`, where `<source>` is a
provider identifier from `importing/sources.py`. This folder is ignored by git, because the models
usually cannot be redistributed.

GitHub runs the tests at every push on `main` and for every pull request
(`.github/workflows/tests.yml`): on Windows with wxPython, on Linux with KiCad 10, and without
either on Python 3.9. The badge of the README shows the last result on `main`.

## Trying a change in KiCad

Close KiCad, run `tools/install_plugin.py` again (see the [README](../README.md)) and
restart. The script copies `plugin/` and `kimport/` into KiCad's plugins folder; `--dest`
selects another folder.

To leave your own settings alone, start a second KiCad with its own folders: set
`KICAD_CONFIG_HOME`, `KICAD_DOCUMENTS_HOME`, `KICAD_CACHE_HOME`, `KIMPORT_CONFIG`, `TEMP`
and `TMP` to scratch folders before starting `kicad.exe`, and install the plugin with
`--dest` in `<KICAD_DOCUMENTS_HOME>\KiCad\10.0\plugins`. `TEMP` matters: two KiCad with the
same one share the same API address.

## Pictures of the documentation

`python3 tools/make_screenshots.py` makes them again from the real window, with made-up
components. It needs Linux, wxPython, `kicad-cli`, `xvfb-run` and ImageMagick.
`tools/make_icons.py` draws the icons of the plugin.

`python3 tools/make_gifs.py` makes the two animations of the README again, with KiCad itself.
It also needs KiCad 10, Pillow, openbox, xdotool and gifsicle. Run it after a change that shows
in the window.

## Where new code goes

- It reads or writes files, or decides something: `kimport/`, in the first folder that has all
  it needs (see [architecture.md](architecture.md)). It can then be tested without the window.
- It is shown on screen: `plugin/window/`, in `pages/` for one step, in `controls/` if several
  pages use it.
- `tools/install_plugin.py` copies whole folders, so a new module needs no other declaration.
  A new folder needs an `__init__.py`.

## Adding a rule to Standardize

1. Describe it in `RULES`, in `kimport/standard/rules.py`, with its settings and their two
   values (kimport, KLC). The window and the settings file follow.
2. Write its function in `symbols.py` or `footprints.py`: it changes the item it receives, and
   returns what it did, or nothing. Add it to `SYMBOL_RULES` or `FOOTPRINT_RULES`, whose order
   is the order of the fixes.
3. Add a test to `tests/test_standardize.py`.

## Adding a source to the search

Write a module in `kimport/search/` with a `label`, `search(text)` and `fetch(found, folder)`,
as explained at the top of `found.py`. Then give it an identifier and a place in `rank`, in
`found.py`; a label in `label_for`, in `kimport/importing/sources.py`, if it is not one of
`DETECTORS`; and add it to `kimport/app/finder.py`. A site that needs an account only gets an address, in `sites.py`.

## Adding a provider

Add an entry to `DETECTORS` in `kimport/importing/sources.py`: an identifier, a label and a list of
weighted clues. Then add a matching synthetic archive to `tests/fixtures.py` and a case to
`test_detect_source`.

## Releasing a version

The version number is in both `pyproject.toml` and `kimport/__init__.py`.
