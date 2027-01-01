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
provider identifier from `importing/sources.py`. This folder is ignored by git, because the
models usually cannot be redistributed. An archive only in the old KiCad format, or with no KiCad file
at all, fails there: these tests do not use `kicad-cli`.

`tests/test_safety.py` checks what the README promises about the files of the user ("Why an
LLM?"): nothing written before "Apply", backups identical to the originals, a failed write that
breaks no file, no file written elsewhere. It works on a library already in use, and records
every file that Python opens for writing. Change a promise and its test together. Two promises
are checked elsewhere: the pads and the pins in `test_standardize.py`, the copy of the library
tables in `test_registration.py`.

### On GitHub

`.github/workflows/tests.yml` runs the tests at every push on `main` and for every pull request.
The badge of the README shows the last result on `main`.

| Job | What it has | What it skips |
| --- | --- | --- |
| Windows | Python 3.11 and wxPython 4.2, like KiCad 10. Runs `pyflakes` too | What needs `kicad-cli` |
| Linux with KiCad 10 | The latest KiCad 10.0, wxPython, a virtual screen | |
| Command line alone | Python 3.9, the oldest supported | The window, and what needs `kicad-cli` |

The real archives (`tests/corpus/`) are never there. The log of a job lists the tests it skipped,
and why.

## Trying a change in KiCad

Close KiCad, run `tools/install_plugin.py` again (see the [README](../README.md)) and
restart. The script copies `plugin/` and `kimport/` into KiCad's plugins folder; `--dest`
selects another folder.

The title of the window shows the branch and the commit that were installed, for example
`kimport 0.10.7 (feature/3d-view, 1a2b3c4)`. On `main`, and in a release, it shows the version
only. Changes that are not committed are not told. A `.zip` downloaded from GitHub does not know
its branch either.

To leave your own settings alone, start a second KiCad with its own folders: set
`KICAD_CONFIG_HOME`, `KICAD_DOCUMENTS_HOME`, `KICAD_CACHE_HOME`, `KIMPORT_CONFIG`, `TEMP`
and `TMP` to scratch folders before starting `kicad.exe`, and install the plugin with
`--dest` in `<KICAD_DOCUMENTS_HOME>\KiCad\10.0\plugins`. `TEMP` matters: two KiCad with the
same one share the same API address.

## Pictures of the documentation

`python3 tools/make_screenshots.py` makes them again from the real window, with made-up
components. It needs Linux, wxPython, `kicad-cli`, `xvfb-run` and ImageMagick.
`tools/make_icons.py` draws the icons of the plugin.

`python3 tools/make_gifs.py` makes the two animations of the README again, with KiCad itself, in
about two minutes. `use` or `install` after the command makes only one. It also needs KiCad 10,
Pillow, openbox, xdotool, gifsicle, and the Inter and DejaVu fonts. `use` shows a real search,
so it also needs the libraries of KiCad and access to easyeda.com. On Ubuntu 24.04, with the
`ppa:kicad/kicad-10.0-releases` repository:

```
sudo apt install --no-install-recommends kicad kicad-symbols kicad-footprints \
    python3-wxgtk4.0 python3-pil xvfb xauth imagemagick openbox xdotool gifsicle \
    fonts-inter fonts-dejavu-core
```

Run both scripts after a change that shows in the window, then look at the result:

- `use` finds the buttons of kimport by itself. `install` clicks at fixed places in KiCad and in
  the Libraries step: if one of them moves, correct the numbers in `install()`.
- Both scripts work in `/tmp/my_board`, delete it at the end, and refuse to start if it exists.
- Only show made-up components: the models of the providers usually cannot be redistributed.
  The search of `use` shows names only, and imports nothing.

## Where new code goes

- It reads or writes files, or decides something: `kimport/`, in the first folder that has all
  it needs (see [architecture.md](architecture.md)). It can then be tested without the window.
- It is shown on screen: `plugin/window/`, in `pages/` for one step, in `controls/` if several
  pages use it.
- `tools/install_plugin.py` copies whole folders, so a new module needs no other declaration.
  A new folder needs an `__init__.py`.

## Adding a source to the search

Write a module in `kimport/search/` with a `label`, `search(text)` and `fetch(found, folder)`,
as explained at the top of `found.py`. Then give it an identifier and a place in `rank`, in
`found.py`; a label in `label_for`, in `kimport/importing/sources.py`, if it is not one of
`DETECTORS`; and add it to `kimport/app/finder.py`. A site that needs an account only gets an
address, in `sites.py`.

The tests never go on the internet: `conftest.py` refuses every request, and `fixtures.py` has a
made-up answer of EasyEDA and a small program in place of the converter. So also try a change
with the real site (the second command needs a library, see `setup`):

```
python -m kimport search NE555P
python -m kimport search NE555P --get C46749 --converter --dry-run
```

## Updating easyeda2kicad

Read what changed in the new version, its licence included. Then change `VERSION`, `URL` and
`SHA256` together in `kimport/search/converter.py`, with the values of the `.whl` file on
[PyPI](https://pypi.org/project/easyeda2kicad/#files), and import a few real parts as above. Each
version has its own folder: kimport asks the user again before it downloads the new one.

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

The version number is in `pyproject.toml`, `kimport/__init__.py` and the README (Status); a test
checks that they are the same. When the tests are green on `main`, make the file of the release
from the tag, so that it holds nothing else than the repository:

```
git archive --prefix=kimport-X.Y.Z/ -o kimport-X.Y.Z.zip vX.Y.Z \
    kimport plugin tools/install_plugin.py doc README.md LICENSE
```

Try it: extract it, run `tools/install_plugin.py` from it. Then publish the release on GitHub
with this file, and what changed for the user.
