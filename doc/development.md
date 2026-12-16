# Development

## Running the tests

```
pip install -e ".[dev]"
python -m pytest
```

The tests build small synthetic archives that mimic each provider (`tests/fixtures.py`)
and work in temporary folders, so your KiCad settings are not touched. Tests that need
wxPython are skipped if it is not installed.

To test real archives, put them in `tests/corpus/<source>/`, where `<source>` is a
provider identifier from `sources.py`. This folder is ignored by git, because the models
usually cannot be redistributed.

## Trying a change in KiCad

Close KiCad, run `tools/install_plugin.py` again (see the [README](../README.md)) and
restart. The script copies `plugin/` and `kimport/` into KiCad's plugins folder; `--dest`
selects another folder.

## Adding a provider

Add an entry to `DETECTORS` in `kimport/sources.py`: an identifier, a label and a list of
weighted clues. Then add a matching synthetic archive to `tests/fixtures.py` and a case to
`test_detect_source`.

## Releasing a version

The version number is in both `pyproject.toml` and `kimport/__init__.py`.
