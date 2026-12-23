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

`python3 tools/make_gifs.py` makes the two animations of the README again, with KiCad itself.
It also needs KiCad 10, Pillow, openbox, xdotool and gifsicle. Run it after a change that shows
in the window.

## Adding a provider

Add an entry to `DETECTORS` in `kimport/importing/sources.py`: an identifier, a label and a list of
weighted clues. Then add a matching synthetic archive to `tests/fixtures.py` and a case to
`test_detect_source`.

## Adding a rule to the Standardize step

1. Describe it in `RULES`, in `kimport/standard/rules.py`: identifier, kind, texts, and its
   settings with the value of kimport and the one of the KLC. The settings panel builds itself
   from this list. A saved configuration that does not know the rule takes the value of kimport.
2. Write a function in `symbols.py` or `footprints.py` and add it to `SYMBOL_RULES` or
   `FOOTPRINT_RULES`: the rules run in the order of that dictionary. The function changes the
   item it receives and returns what it did, or `None` if there was nothing to do. It returns
   `unsure(text, why)` when the user must confirm.
3. Add a test in `tests/test_standardize.py`, and a line in the table of
   [usage.md](usage.md#standardization).

A fix that changes a pad, or the pad a pin goes to, is dropped by the engine.

## Releasing a version

The version number is in `pyproject.toml`, `kimport/__init__.py` and the README (Status).
