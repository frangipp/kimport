<div align="center">

<img src="plugin/icons/kimport-dark-48.png" alt="" width="48">

# kimport

**From the downloaded `.zip` to your KiCad library, in a few clicks.**

[![tests](https://github.com/frangipp/kimport/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/frangipp/kimport/actions/workflows/tests.yml?query=branch%3Amain)
[![KiCad 10](https://img.shields.io/badge/KiCad-10-314CB0?logo=kicad&logoColor=white)](https://www.kicad.org/)
![Windows 11](https://img.shields.io/badge/Windows-11-0078D4)
![No dependency](https://img.shields.io/badge/dependencies-none-2ea44f)
[![MIT license](https://img.shields.io/badge/license-MIT-2ea44f)](LICENSE)

[Installation](#installation-windows) · [Usage](doc/usage.md) · [Is it safe?](#why-an-llm)

</div>

A KiCad 10 plugin that imports components downloaded from the web (symbol,
footprint and 3D model) into your own libraries.

Give it the `.zip` you got from Mouser/SamacSys, SnapEDA, Ultra Librarian, etc.:
kimport sorts the files into your library, links them together, tidies them up and
registers the library in KiCad.

![An import, from the archive to KiCad: drop the .zip, compare before and after, apply, then place the symbol](doc/images/kimport_use.gif)

## Features

- **Archive import**: finds the symbols, footprints and 3D models in the archive
  and detects the provider. Unknown sources are imported too.
- **Search by part number**: in your libraries, those of KiCad and EasyEDA / LCSC, with an
  import in one click. For SnapMagic, Ultra Librarian, SamacSys and Mouser, kimport opens the
  right page and picks up the archive you download.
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

| Standardize: before and after | Review: what will change, conflicts included |
| --- | --- |
| ![kimport Standardize step: a component before and after](doc/images/kimport_standardize.png) | ![kimport Review step: pending changes of the library, a conflict to resolve](doc/images/kimport_review.png) |

## Installation (Windows)

![Installation: enable the KiCad API, run the command, click the new button, choose a folder](doc/images/kimport_install.gif)

1. Get kimport: **Code > Download ZIP** at the top of this page, then extract it (or
   `git clone https://github.com/frangipp/kimport.git`).
2. In KiCad, open **Preferences > Plugins** and check **Enable KiCad API**.
3. Close KiCad, then run this from the kimport folder, in PowerShell:
   ```powershell
   & "C:\Program Files\KiCad\10.0\bin\python.exe" tools\install_plugin.py
   ```
4. Start KiCad and open the PCB editor: **Import components** is in the toolbar.
5. Click it. The first time, the **Libraries** step opens: choose your project folder,
   then a name and a folder for your library, and click **Save**.

To uninstall, run the same command with `--uninstall`. Your libraries stay.

## Compatibility

| | Supported |
| --- | --- |
| KiCad | 10.0 (tested with 10.0.3). Other versions are not supported. |
| Windows | Windows 11, 64-bit (tested) |
| Linux, macOS | Not supported yet. The automated tests pass on Linux, but the plugin is not used there: expect problems. Nothing is tested on macOS. |
| Python | The one shipped with KiCad. The command line alone needs Python 3.9 or later. |

## Status

Version 0.10.3, under development.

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

## Documentation

- [Usage](doc/usage.md): command line, settings, troubleshooting
- [Architecture](doc/architecture.md): tools, role of each module, how an import works
- [Development](doc/development.md): setup, tests, adding a provider

## Why an LLM?

This is a small project, and I chose to build it with an LLM to save time. That makes
checking more important, not less: a tool that writes in your libraries has to earn your
trust, whoever typed the code. So kimport is built to be checked, not believed.

**On your computer**

- **You see everything before it happens.** In the window, nothing is written to a library
  before you click **Apply**, and every change is listed first.
- **There is a way back.** Each library file is copied to the `.kimport/backups` folder of the
  library before it is changed or removed: to undo, copy it back. If a write fails (disk full,
  for example), the file keeps its previous content.
- **Pads and pins are protected.** After every fix, kimport compares the pads and the pins
  with the original. A fix that moved a pad, or changed the pad a pin goes to, is dropped.
- **It stays in its place.** kimport writes in the folders of your libraries, in the library
  tables and favourites of KiCad (after a copy), and in its own settings folder. No
  administrator rights, nothing else to install.
- **It asks before it downloads a program.** To convert an EasyEDA part, kimport needs
  `easyeda2kicad`. It is downloaded once, only if you agree, and its checksum is verified.
- **It says what it sends.** A search sends the part number to easyeda.com, an import from
  EasyEDA asks it for that part, and nothing else about you or your project is sent. Untick
  **Search EasyEDA / LCSC too** to search only on your computer.
- **Archives are not trusted.** Nothing inside a `.zip` is ever run, and an archive that
  tries to write outside its folder is refused.

**In the code**

- **It is tested at every change.** GitHub runs more than 160 automated tests, on Windows and
  on Linux with KiCad 10, and [the results are public](https://github.com/frangipp/kimport/actions/workflows/tests.yml).
  Some check the promises above, one by one: see [test_safety.py](tests/test_safety.py). A bug
  fix has to come with its own test.
- **It has met real files.** kimport was tried on 371 archives downloaded from the usual
  providers, and corrected where they surprised it.
- **You can read it.** Plain Python, no dependency, and an
  [architecture page](doc/architecture.md) that says what each module does and what it must
  never do.

It is still a young project: compare an important part with its datasheet, as you would for any
downloaded component. If something looks wrong,
[open an issue](https://github.com/frangipp/kimport/issues).

## License

[MIT](LICENSE). EasyEDA parts are converted by
[easyeda2kicad](https://github.com/uPesy/easyeda2kicad.py), a separate program (AGPL-3.0) that
is not part of kimport: it is downloaded from PyPI only if you agree. The components you import
keep the terms of the site they come from: for EasyEDA, see
[Conditions of EasyEDA](doc/usage.md#conditions-of-easyeda).
