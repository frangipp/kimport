# kimport

A KiCad 10 plugin that imports components downloaded from the web (symbol,
footprint and 3D model) into your own libraries in a few clicks.

Give it the `.zip` you got from Mouser/SamacSys, SnapEDA, Ultra Librarian, etc.:
kimport sorts the files into your library, links them together and registers the
library in KiCad.

![kimport review step: pending changes of the library, a conflict to resolve](doc/images/kimport_review.png)

## Features

- **Archive import**: finds the symbols, footprints and STEP models in the archive
  and detects the provider. Unknown sources are imported too.
- **Search by part number**: in your libraries, those of KiCad and EasyEDA / LCSC, with an
  import in one click. For SnapMagic, Ultra Librarian and SamacSys, kimport opens the right
  page and picks up the archive you download.
- **Automatic linking**: symbol → footprint → 3D model, with 3D paths relative to
  the KiCad project.
- **Several libraries**, each with its own folder layout, registered in the project
  tables or the global ones.
- **One window, four steps**: libraries, import, standardize, review. The
  band at the top follows that order, and every step can be opened at any time.
- **Standardization**: symbols and footprints follow the
  [KiCad Library Convention](https://klc.kicad.org/) (fields, texts, line widths,
  courtyard), and a misplaced 3D model is laid on its pads. Every fix is shown before
  and after, and can be left out.
- **Review before writing**: imports and removals wait in the Review step, where the
  whole library is shown as a tree (symbols, footprints, 3D models) with what will
  change, a small drawing of the selected part, and a filter. Nothing is written
  before "Apply".
- **Conflict handling, item by item**: replace, keep both, or keep the existing one.
  Files are backed up before they are changed.
- **Archive history**: one row per archive, with every library that holds it.
- **Downloads watcher**: new archives in the Downloads folder are offered for import.
- **Command line**: the same features without opening KiCad.

The position and size of the pads never change, nor does the pad each pin goes to. Three
sets of values are possible: the ones kimport recommends, the strict KiCad convention, or
your own (line widths, rounded pads, pin length…).

![kimport Standardize step: a component before and after](doc/images/kimport_standardize.png)

## Compatibility

| | Supported |
| --- | --- |
| KiCad | 10.0 (tested with 10.0.3). Other versions are not supported. |
| Windows | Windows 11, 64-bit (tested) |
| Linux, macOS | Not tested. The code has paths for both, but expect problems. |
| Python | The one shipped with KiCad. The command line alone needs Python 3.9 or later. |

## Status

Version 0.10.0, under development.

| Step | State |
| --- | --- |
| Archive import, library management, KiCad integration | Working |
| Standardize: fields, texts, line widths, courtyard, 3D model position | Working |
| Standardize: silkscreen, pin 1 mark, pins on the grid, KiCad symbols for simple parts | Planned |
| Component search by part number | New, to be tested more |
| Packaging for the KiCad Plugin and Content Manager | Planned |

Current limits:

- Reopen the project in KiCad to see a newly created library.
- In KiCad 10 the button only appears in the PCB editor.
- If an archive offers several footprints for one symbol, you choose the link yourself.
- The position of a 3D model is only checked for surface-mount parts.
- A VRML (`.wrl`) model is only imported when the archive has no STEP model for the footprint.
  KiCad shows it in 3D but leaves it out of STEP exports, and its position is not checked.
- EasyEDA has no official API: its search may stop working without notice. Its models are not
  verified by the manufacturers: compare them with the datasheet.
- Provider detection still has to be confirmed on a larger set of real archives.

## Installation (Windows)

1. In KiCad, open **Preferences > Plugins** and check **Enable KiCad API**.
2. Close KiCad, then run this from the repository folder, in PowerShell:
   ```powershell
   & "C:\Program Files\KiCad\10.0\bin\python.exe" tools\install_plugin.py
   ```
3. Start KiCad and open the PCB editor: **Import components** is in the toolbar.
4. Click it. The first time, the **Libraries** step opens: choose your project folder,
   then a name and a folder for your library, and click **Save**.

   ![kimport Libraries step](doc/images/kimport_libraries.png)

To uninstall, run the same command with `--uninstall`.

## Documentation

- [Usage](doc/usage.md): command line, settings, troubleshooting
- [Architecture](doc/architecture.md): tools, role of each module, how an import works
- [Development](doc/development.md): setup, tests, adding a provider

## Why an LLM?

This is a small project, and I chose to build it with an LLM to save time. I try to
keep it documented well enough to be easy to understand and pick up.

## License

[MIT](LICENSE). EasyEDA parts are converted by
[easyeda2kicad](https://github.com/uPesy/easyeda2kicad.py), a separate program (AGPL-3.0) that
is not part of kimport: it is downloaded from PyPI only if you agree.
