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

![An import, up to KiCad: look for a part number or drop a .zip, compare before and after, apply, then place the symbol](doc/images/kimport_use.gif)

## Features

- **Archive import**: finds the symbols, footprints and 3D models in the archive
  and detects the provider. Unknown sources are imported too.
- **Search by part number**: in your libraries, those of KiCad and EasyEDA / LCSC, with an import
  in one click. For SnapMagic, Ultra Librarian, SamacSys and Mouser, kimport opens the right page
  and picks up the archive you download.
- **You choose [where to search](doc/usage.md#sources-of-the-search)**: switch a source off, see
  where the KiCad libraries are, or add your other libraries by writing their path.
- **Automatic linking**: symbol → footprint → 3D model, with 3D paths relative to
  the KiCad project.
- **Several libraries** for [each project](doc/usage.md#projects), each with its own folder layout,
  registered in the project tables or the global ones. kimport opens on the project open in KiCad.
- **Your libraries are [found for you](doc/usage.md#libraries-you-already-have)**: kimport reads
  the tables of KiCad, or a folder, and fills in the paths. Adding a library changes none of its
  files.
- **One window, four steps**: libraries, import, standardize, review. The
  band at the top follows that order, and every step can be opened at any time.
- **Standardization**: symbols and footprints follow the
  [KiCad Library Convention](https://klc.kicad.org/) (fields, texts, line widths,
  courtyard), and a misplaced 3D model is laid on its pads. Every fix is shown before
  and after, and can be left out. A click on the 3D model opens a 3D view on its pads.
- **Pins checked against pads**: a pin without a pad, or a pad without a pin, is told in red
  before the import: the footprint is to correct by hand.
- **Review before writing**: imports and removals wait in the Review step, where the
  whole library is shown as a tree (symbols, footprints, 3D models) with what will
  change, a small drawing of the selected part, and a filter. Nothing is written
  before "Apply".
- **Conflict handling, item by item**: replace, keep both, or keep the existing one.
  Every "Apply" is a version in the history of the library: undo one, or go back to it.
- **Archive history**: one row per archive, with every library that holds it.
  The archives not imported yet are still there the next time you open kimport.
- **Downloads watcher**: new archives in the Downloads folder are offered for import.
- **Command line**: the same features without opening KiCad.

> [!NOTE]
> **EasyEDA / LCSC parts have their own conditions.** The models come from the library of
> EasyEDA, and [its terms](https://easyeda.com/page/legal) speak of noncommercial use: read them
> before you use a part in a product that you sell. The search sends the part number to an
> address that EasyEDA does not document. You can switch it off. Details:
> [Conditions of EasyEDA](doc/usage.md#conditions-of-easyeda).

The position and size of the pads never change, nor does the pad each pin goes to. Three
sets of values are possible: the ones kimport recommends, the strict KiCad convention, or
your own (line widths, rounded pads, pin length…).

| Standardize: before and after | Review: what will change, conflicts included |
| --- | --- |
| ![kimport Standardize step: a component before and after](doc/images/kimport_standardize.png) | ![kimport Review step: pending changes of the library, a conflict to resolve](doc/images/kimport_review.png) |

## Installation (Windows)

![Installation: enable the KiCad API, run the command, click the new button, choose a folder](doc/images/kimport_install.gif)

1. Get kimport: download the `kimport-….zip` file of the
   [latest release](https://github.com/frangipp/kimport/releases/latest), then extract it.
2. In KiCad, open **Preferences > Plugins** and check **Enable KiCad API**.
3. Close KiCad, then run this from the kimport folder, in PowerShell:
   ```powershell
   & "C:\Program Files\KiCad\10.0\bin\python.exe" tools\install_plugin.py
   ```
4. Start KiCad and open the PCB editor: **Import components** is in the toolbar.
5. Click it. The first time, the **Libraries** step opens on your project: choose a name and
   a folder for your library, and click **Save**. If you already have
   libraries, click **Detect…** instead of writing their paths.

To update, do steps 1 and 3 again with the new version: your settings and your libraries
stay. To uninstall, run the same command with `--uninstall`: your libraries stay too.

## Compatibility

| | Supported |
| --- | --- |
| KiCad | 10.0 (used with 10.0.3 on Windows; the automated tests run with the latest 10.0). Other versions are not supported. |
| Windows | Windows 11, 64-bit (tested) |
| Linux, macOS | Not supported yet. The automated tests pass on Linux, but the plugin is not used there: expect problems. Nothing is tested on macOS. |
| Python | The one shipped with KiCad. The command line alone needs Python 3.9 or later. |

## Status

Version 0.10.7, under development. What changed: see the
[releases](https://github.com/frangipp/kimport/releases).

| Step | State |
| --- | --- |
| Archive import, library management, KiCad integration | Working |
| Standardize: fields, texts, names, line widths, courtyard, 3D model position | Working |
| Standardize: silkscreen, pin 1 mark | Experimental, off by default |
| Standardize: pins on the grid, KiCad symbols for simple parts | Planned |
| Component search by part number | New, to be tested more |
| Packaging for the KiCad Plugin and Content Manager | Planned |

Current limits:

- Reopen the project in KiCad to see a newly created library.
- In KiCad 10 the button only appears in the PCB editor.
- If an archive has several footprints and none can be told to be the one of the symbol, you
  choose it in the Standardize step.
- The position of a 3D model is not checked when its contacts and pins do not match the pads:
  connectors sunk in a cutout of the board, or models drawn without their pins.
- A VRML (`.wrl`) model is only imported when the archive has no STEP model for the footprint.
  KiCad shows it in 3D but leaves it out of STEP exports, and its position is not checked.
- EasyEDA has no official API: its search may stop working without notice. Its models are not
  verified by the manufacturers: compare them with the datasheet.

## Documentation

- [Usage](doc/usage.md): command line, settings, troubleshooting
- [Architecture](doc/architecture.md): tools, role of each module, how an import works
- [Position of the 3D models](doc/model-placement.md): how a model finds its place, known limits
- [Development](doc/development.md): setup, tests, adding a provider

## Why an LLM?

This is a small project, and I chose to build it with an LLM to save time. That makes
checking more important, not less: a tool that writes in your libraries has to earn your
trust, whoever typed the code. So kimport is built to be checked, not believed.

**On your computer**

- **You see everything before it happens.** In the window, nothing is written to a library
  before you click **Apply**, and every change is listed first.
- **There is a way back.** kimport keeps every version of a library in its `.kimport` folder: one
  before the first change, then one for each "Apply". What was changed outside kimport is kept as
  well, as soon as kimport sees it. **History…**, in the Review step, undoes a change or goes
  back to a version, and asks before it replaces something that changed again since. If a write
  fails (disk full, for example), the file keeps its previous content.
- **Pads and pins are protected.** After every fix, kimport compares the pads and the pins
  with the original. A fix that moved a pad, or changed the pad a pin goes to, is dropped.
- **It stays in its place.** kimport writes in the folders of your libraries, in the library
  tables and favourites of KiCad (after a copy), and in its own settings folder. No
  administrator rights, nothing else to install.
- **It asks before it downloads a program.** To convert an EasyEDA part, kimport needs
  `easyeda2kicad`. It is downloaded once, only if you agree, and its checksum is verified.
- **It says what it sends.** A search sends the part number to easyeda.com, an import from
  EasyEDA asks it for that part, and nothing else about you or your project is sent. Switch
  **EasyEDA / LCSC** off with the **Sources…** button to search only on your computer.
- **Archives are not trusted.** Nothing inside a `.zip` is ever run, and an archive that
  tries to write outside its folder is refused.

**In the code**

- **It is tested at every change.** GitHub runs more than 180 automated tests, on Windows and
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

## Credits

The code and the icon of kimport were made for it, and no file of another project is included.
kimport relies on the work of others:

| | What kimport does with it | Licence |
| --- | --- | --- |
| [KiCad](https://www.kicad.org/) | Runs inside it, calls `kicad-cli`, reads the libraries installed with it. Visible in the pictures of this page | GPL-3.0 or later; [libraries](https://www.kicad.org/libraries/license/): CC-BY-SA 4.0 with an exception for your designs |
| [KiCad Library Convention](https://klc.kicad.org/) | Follows its rules and values in the Standardize step | |
| [Python](https://www.python.org/) and [wxPython](https://wxpython.org/) | Uses the ones that come with KiCad | PSF License; wxWindows Library Licence |
| [easyeda2kicad](https://github.com/uPesy/easyeda2kicad.py), by uPesy | Runs it as a separate program to convert EasyEDA parts. Downloaded from PyPI, only if you agree | AGPL-3.0 |
| [EasyEDA / LCSC](https://easyeda.com) | Searches its library: JLCEDA/EasyEDA Official Library | [Terms of EasyEDA](https://easyeda.com/page/legal) |

kimport is an independent project: it is not made or approved by KiCad, EasyEDA, or the sites
that provide the components.

## License

[MIT](LICENSE), for kimport itself. The components you import keep the terms of the site they
come from.
