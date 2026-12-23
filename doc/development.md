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

## Releasing a version

The version number is in both `pyproject.toml` and `kimport/__init__.py`.
