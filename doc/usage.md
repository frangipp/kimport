# Usage

## The window

kimport works in a single window. The band at the top lists the steps in the order
they are used; click any of them to open it. The library chosen on the right of the
band (**Active library**) receives the imports and is the one shown in the Review
step. Each step has its own log under its buttons.

1. **Libraries**: the KiCad project, the libraries and their folder layout, and how
   each one is added to KiCad. Changes are written by **Save**; leaving the step with
   unsaved changes asks whether to save them.
2. **Import**: drop `.zip` archives or component folders on the dashed area or on the
   list, or click the dashed area to choose archives. The list keeps one row per
   archive, with every library that holds it. Select rows and click **Import
   selected**: kimport prepares them and opens the Review step. **Forget selected**
   removes rows from the list (the files stay in the libraries). The field to search a
   part by its reference is a placeholder for a later version.
3. **Standardize**: placeholder for a later version.
4. **Review**: the active library as it will be once the changes are applied.
   - Components are grouped: symbol, footprint, 3D model. A small hollow circle marks
     the ones added outside kimport; the kimport icon marks the imported ones; a blue
     `+` marks a pending import.
   - Colours and labels say what will happen: new (green), replaced (orange),
     removed (red), conflict (yellow).
   - The totals at the top count the changes. The filter field and the **Show** list
     narrow the tree (pending changes, conflicts, imported with kimport, added outside
     kimport).
   - Select a component to see a small drawing of its symbol and footprint (needs
     `kicad-cli`), choose what to do for each conflict, or remove it.
   - **Remove selected** (or Del) marks whole components; untick on the right the
     symbol, footprint or 3D model to keep. A 3D model still used by a footprint is
     kept, and so is a symbol from which another one is derived.
   - **Apply** writes everything. It is greyed out while a conflict has no choice.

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

A component identical to the one in the library is skipped. If it differs, the window
asks, in the Review step, what to do with each item in conflict. On the command line
the policy (`--policy`) decides for all of them:

- `replace`: the new version takes over, the old one is backed up;
- `rename`: both are kept, the new one with a suffix (`_1`);
- `skip`: the library is left as it is.

## Files written

Characters that KiCad does not accept in a library name, such as spaces, become `_`.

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

The settings are stored in `%APPDATA%\kimport\config.json`, with a copy of the previous
version in `config.json.bak`. If the file is damaged, it is set aside as
`config.damaged-<date>.json`, the copy is used, and kimport tells you.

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
- Close KiCad and run `tools/install_plugin.py` again, for example after moving or
  updating KiCad: the plugin starts with the Python of the KiCad it was installed for.

**A new library does not appear in KiCad**

KiCad reads the project tables when the project is opened: close and reopen it. Until
then, do not confirm KiCad's *Manage Libraries* dialogs, because KiCad would write its
old list back.

**An imported component does not appear**

Reopen the symbol or footprint editor, or restart KiCad.
