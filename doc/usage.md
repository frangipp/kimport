# Usage

## Command line

The core runs without KiCad (Python 3.9 or later, no dependency). Run it from the
repository folder:

```
python -m kimport setup --project "C:\path\MyProject" --root "C:\path\Libraries" --name MyLib
python -m kimport import LIB_TPS62130RGTR.zip
```

| Command | Purpose |
| --- | --- |
| `setup` | Create or edit a library and register it in KiCad |
| `libs` / `use NAME` | List the libraries / choose the active one |
| `detect ZIP...` | Analyse archives without writing anything |
| `import ZIP...` | Import archives into the active library (`--lib` for another one) |
| `list` / `history` | Imported components / history of a library |
| `copy REF --to LIB` | Add an imported component to another library |
| `remove REF` | Remove a component from a library |
| `relink [--all]` | Recompute the 3D paths, e.g. after moving the project |
| `watch` | Watch the Downloads folder and import new archives |

`python -m kimport COMMAND --help` lists the options of a command. `import` and
`watch` accept `--dry-run`.

## Conflicts

A component identical to the one in the library is skipped. If it differs, the policy
(`--policy`, or the choice in the window) decides:

- `replace`: the new version takes over, the old one is backed up;
- `rename`: both are kept, the new one with a suffix (`_1`);
- `skip`: the library is left as it is.

## Files written

Default layout of a library. It can be edited, with `{name}` standing for the library
name:

```
<root>/
  MyLib.kicad_sym     all the symbols
  MyLib.pretty/       one .kicad_mod file per footprint
  MyLib3D/            STEP models
  .kimport/           history, backups/ and trash/
```

Deleting a library together with its files moves them to `.kimport/trash/`. Empty
that folder by hand when you no longer need them.

The settings are stored in `%APPDATA%\kimport\config.json`.

## 3D model paths

Footprints store the path of their 3D model relative to the KiCad project folder, for
example `../Libraries/MyLib3D/part.step`. It stays valid as long as the project and the
libraries keep the same relative position. If they are on different Windows drives, the
path is absolute.

Only one project is configured at a time. When you change it, the paths of existing
footprints are updated.

## Troubleshooting

**The button does not appear in the PCB editor**

- Check in **Preferences > Plugins** that the API is enabled and that kimport is listed
  without an error.
- KiCad shows the button only once the plugin's Python environment is ready. If this
  fails, recreate the environment from the same panel, then restart KiCad.
- The environment is in
  `%LOCALAPPDATA%\kicad\10.0\python-environments\io.github.kimport.importer`.

**A new library does not appear in KiCad**

KiCad reads the project tables when the project is opened: close and reopen it. Until
then, do not confirm KiCad's *Manage Libraries* dialogs, because KiCad would write its
old list back.

**An imported component does not appear**

Reopen the symbol or footprint editor, or restart KiCad.
