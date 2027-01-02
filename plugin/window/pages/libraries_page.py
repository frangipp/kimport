"""First step of the window: the project folder, the libraries (add, delete,
layout) and the KiCad integration of each library.

Each project has its own libraries. Another project is opened at once (``choose_project``), with
the libraries that it had the last time.

The page edits a copy of the settings (``kimport.app.settings.SettingsEdit``): nothing else is
written before "Save". The window asks what to do with unsaved changes (``dirty``) when
the page is left. It is called back once the settings are written
(``on_settings_saved``). Questions are asked in the banner of the window (``window.ask``),
never in a message box: any change on the page withdraws them.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Collection, Dict, List, Optional

import wx

from kimport.app.config import Config, same_folder
from kimport.app.session import Session
from kimport.app.settings import SettingsEdit
from kimport.libraries.library import Library, Sizes
from kimport.files import norm_path
from kimport.libraries.profile import (DEFAULT_LAYOUT, LAYOUTS, LibraryProfile,
                                       clean_library_name, layout_tree)
from window.controls.cover import Cover
from window.controls.theme import Dark, set_enabled
from window.controls.widgets import (CopyableLines, CopyableText, DropDown, LogView, PathPicker,
                                     ScrolledPage, readable_size)
from window.pages.detect_panel import DetectPanel

if TYPE_CHECKING:
    from window.main_window import MainFrame

TREE_LINES = 10
CUSTOM = "Custom"                      # shows the path of each part
WELCOME = ("This project has no library in kimport yet. Click Detect… to use the ones you already "
           "have, or fill in these fields for a new one.")


class LibrariesPage(wx.Panel):
    FIELDS = (("name", "Library name:"),
              ("symbols", "Symbol file:"),
              ("footprints", "Footprint folder:"),
              ("models", "3D model folder:"))

    def __init__(self, parent, session: Session, window: "MainFrame",
                 on_next: Callable[[], None]):
        super().__init__(parent)
        self.session, self.window = session, window
        self.loading = False
        self.sizes: Dict[str, Sizes] = {}
        self.custom = False                    # the paths are shown
        self.asked = ""                        # a click on the answer must not ask it again
        self.main = main = wx.Panel(self)
        self.cover = Cover(self, self.close_detect)
        self.detect = DetectPanel(self.cover, window, self.add_found, self.close_detect)
        self.cover.hold(self.detect)

        # Scrollable body: on a small screen the page scrolls instead of overflowing.
        self.body = ScrolledPage(main)
        inner = wx.BoxSizer(wx.VERTICAL)
        inner.Add(self._project_box(), 0, wx.EXPAND | wx.ALL, 8)
        inner.Add(self._library_box(), 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.body.SetSizer(inner)

        actions = wx.BoxSizer(wx.HORIZONTAL)
        self.save_btn = wx.Button(main, label="Save")
        self.save_btn.Bind(wx.EVT_BUTTON, lambda e: self.save())
        self.revert_btn = wx.Button(main, label="Undo changes")
        self.revert_btn.Bind(wx.EVT_BUTTON, lambda e: self.load(session.cfg))
        actions.Add(self.save_btn, 0, wx.RIGHT, 6)
        actions.Add(self.revert_btn, 0)
        actions.AddStretchSpacer()
        self.next_btn = wx.Button(main, label="Next: Import  →")
        self.next_btn.Bind(wx.EVT_BUTTON, lambda e: on_next())
        actions.Add(self.next_btn, 0)

        self.log = LogView(main)
        self.log.SetMinSize(self.FromDIP(wx.Size(-1, 80)))

        v = wx.BoxSizer(wx.VERTICAL)
        v.Add(self.body, 1, wx.EXPAND)
        v.Add(actions, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        v.Add(self.log, 0, wx.EXPAND | wx.ALL, 8)
        main.SetSizer(v)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(main, 1, wx.EXPAND)
        outer.Add(self.cover, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.load(session.cfg)

    def load(self, cfg: Config) -> None:
        """Show ``cfg`` (a copy of it is edited)."""
        self.loading = True
        self.edit = SettingsEdit(cfg)
        if not self.cfg.libraries:
            self.edit.add(LibraryProfile())
        names = self.cfg.names()
        self.cur = names.index(self.cfg.active) if self.cfg.active in names else 0
        self.choice.Set(self.cfg.names())
        self.project.SetPath(self.cfg.project_dir)
        self._load(self.cur)
        self.saved = None if not cfg.configured else self._state()
        self.loading = False
        self._edited()

    @property
    def cfg(self) -> Config:
        """The edited copy."""
        return self.edit.cfg

    def _state(self) -> tuple:
        """What can be changed on the page, to know whether it was."""
        p = self._read()
        libs = list(self.cfg.libraries)
        libs[self.cur] = p
        return (self.project.GetPath().strip(), tuple(repr(x) for x in libs), len(self.edit.deleted))

    @property
    def dirty(self) -> bool:
        return self.saved is None or self._state() != self.saved

    @property
    def unsaved(self) -> bool:
        """Something was typed about the libraries of this project."""
        if self.saved is None:
            return bool(self._read().root)
        return self._state()[1:] != self.saved[1:]

    def show_sizes(self, sizes: Dict[str, Sizes]) -> None:
        """Room on the disk, measured in the background: name of a library -> its sizes."""
        self.sizes = sizes
        self._show_size()

    def _show_size(self) -> None:
        self.choice.notes = {}
        for i, p in enumerate(self.cfg.libraries):     # a library may have a new name here
            s = self._size_of(i)
            if self.edit.original(i) is None:
                self.choice.notes[self.choice.GetString(i)] = "new, not saved"
            elif s:
                self.choice.notes[self.choice.GetString(i)] = readable_size(s.files)
        s = self._size_of(self.cur)
        text = "" if self.session.cfg.configured or self._profile().root else WELCOME
        if s:
            text = (f"Size: {readable_size(s.files)} (symbols {readable_size(s.symbols)}, "
                    f"footprints {readable_size(s.footprints)}, 3D models "
                    f"{readable_size(s.models)}). History: {readable_size(s.history)}.")
            if s.leftovers:
                text += (f" Backups and trash of the root folder: {readable_size(s.leftovers)}.")
        if text != self.size.GetValue():
            self.size.set(text)

    def _size_of(self, i: int) -> Optional[Sizes]:
        lib = self.edit.original(i)
        return self.sizes.get(lib.name) if lib else None

    def update_buttons(self) -> None:
        if self.loading:
            return
        dirty = self.dirty
        set_enabled(self.save_btn, dirty and not self.window.busy)
        set_enabled(self.revert_btn, dirty and self.saved is not None)
        set_enabled(self.next_btn, self.saved is not None)
        set_enabled(self.delete_btn, len(self.cfg.libraries) > 1)

    def _edited(self) -> None:
        """Something has changed on the page: a question asked before is out of date."""
        if not self.loading:
            self.window.drop_question()
            self.update_buttons()

    # ------------------------------------------------------------ construction
    def _project_box(self):
        box = wx.StaticBoxSizer(wx.VERTICAL, self.body, "KiCad project")
        sb = box.GetStaticBox()
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.project = PathPicker(sb, on_change=self.on_project,      # the only absolute path
                                  on_done=self.on_project_done)
        row.Add(self.project, 1, wx.EXPAND | wx.RIGHT, 6)
        b = wx.Button(sb, label="Project open in KiCad")
        b.Bind(wx.EVT_BUTTON, lambda e: self.window.find_project())
        row.Add(b)
        box.Add(row, 0, wx.EXPAND | wx.ALL, 6)
        box.Add(CopyableText(sb, "Folder of the .kicad_pro file. Each project has its own "
                                 "libraries. Other paths are relative to it: ${KIPRJMOD} is "
                                 "KiCad's project folder variable."),
                0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
        return box

    def _library_box(self):
        box = wx.StaticBoxSizer(wx.VERTICAL, self.body, "Libraries")
        sb = box.GetStaticBox()
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.choice = DropDown(sb)
        self.choice.Bind(wx.EVT_CHOICE, self.on_choose)
        row.Add(self.choice, 1, wx.RIGHT, 6)
        self.detect_btn = wx.Button(sb, label="Detect…")
        self.detect_btn.SetToolTip("Find the libraries you already have, in KiCad or in a folder, "
                                   "and fill in their settings")
        self.detect_btn.Bind(wx.EVT_BUTTON, lambda e: self.open_detect())
        row.Add(self.detect_btn, 0, wx.LEFT, 4)
        for label, handler in (("New", self.on_new), ("Duplicate", self.on_duplicate),
                               ("Delete", self.on_delete)):
            b = wx.Button(sb, label=label)
            b.Bind(wx.EVT_BUTTON, handler)
            row.Add(b, 0, wx.LEFT, 4)
        self.delete_btn = b
        box.Add(row, 0, wx.EXPAND | wx.ALL, 6)
        self.size = CopyableText(sb)
        self.size.SetForegroundColour(Dark.MUTED)
        box.Add(self.size, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        grid = wx.FlexGridSizer(cols=2, vgap=4, hgap=8)
        grid.AddGrowableCol(1)
        self.root = PathPicker(sb, project=lambda: self.project.GetPath(),
                               on_change=self._update_preview)
        self.fields: Dict[str, wx.TextCtrl] = {}
        self.path_controls: List[wx.Window] = []       # shown for a custom layout
        for key, label in self.FIELDS:
            if key == "symbols":  # the root folder comes right after the name
                grid.Add(wx.StaticText(sb, label="Root folder:"), 0, wx.ALIGN_CENTER_VERTICAL)
                grid.Add(self.root, 1, wx.EXPAND)
                grid.Add(wx.StaticText(sb, label="Layout:"), 0, wx.ALIGN_CENTER_VERTICAL)
                self.layout = DropDown(sb, [*LAYOUTS, CUSTOM])
                self.layout.SetToolTip("How the files are arranged in the root folder, shown "
                                       "below. Custom: write each path")
                self.layout.Bind(wx.EVT_CHOICE, self.on_layout)
                grid.Add(self.layout, 0)
            caption = wx.StaticText(sb, label=label)
            grid.Add(caption, 0, wx.ALIGN_CENTER_VERTICAL)
            t = wx.TextCtrl(sb)
            t.Bind(wx.EVT_TEXT, self.on_field)
            if key != "name":
                t.SetHint(DEFAULT_LAYOUT[key])
                t.SetToolTip("{name} is replaced by the library name. Paths are relative "
                             "to the root folder.")
                self.path_controls += [caption, t]
            self.fields[key] = t
            grid.Add(t, 1, wx.EXPAND)
        box.Add(grid, 0, wx.EXPAND | wx.ALL, 6)

        self.tree = CopyableLines(sb, TREE_LINES, mono=True, fit=True)
        box.Add(self.tree, 0, wx.EXPAND | wx.ALL, 6)
        self.problems = CopyableText(sb)
        self.problems.SetForegroundColour(Dark.WARN)
        box.Add(self.problems, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        box.Add(self._integration_box(sb), 0, wx.EXPAND | wx.ALL, 6)
        return box

    def _integration_box(self, parent):
        box = wx.StaticBoxSizer(wx.HORIZONTAL, parent, "KiCad integration")
        sb = box.GetStaticBox()
        self.kicad = wx.CheckBox(sb, label="Add to KiCad:")
        self.local = wx.RadioButton(sb, label="Local (project)", style=wx.RB_GROUP)
        self.glob = wx.RadioButton(sb, label="Global")
        self.favorite = wx.CheckBox(sb, label="Favorite")
        self.kicad.SetToolTip("Add the library to KiCad's library tables")
        self.local.SetToolTip("This project's library tables")
        self.glob.SetToolTip("KiCad's global library tables (all projects)")
        self.favorite.SetToolTip("Pinned at the top of KiCad's library lists")
        for w in (self.kicad, self.local, self.glob, self.favorite):
            w.Bind(wx.EVT_CHECKBOX if isinstance(w, wx.CheckBox) else wx.EVT_RADIOBUTTON,
                   self.on_field)
            box.Add(w, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)
            if w is self.glob:
                box.AddSpacer(self.FromDIP(16))
        return box

    # ------------------------------------------------------------ editing
    def _profile(self) -> LibraryProfile:
        return self.cfg.libraries[self.cur]

    def _load(self, i: int) -> None:
        self.cur = i
        p = self._profile()
        self.choice.SetSelection(i)
        self.root.SetPath(p.root)
        for key, _ in self.FIELDS:
            self.fields[key].ChangeValue(getattr(p, key))
        self.kicad.SetValue(p.kicad)
        (self.local if p.scope == "project" else self.glob).SetValue(True)
        self.favorite.SetValue(p.favorite)
        self.custom = False
        self._show_size()
        self._update_preview()

    def _read(self) -> LibraryProfile:
        """Profile as typed in the fields."""
        return replace(
            self._profile(),              # keeps what this page does not show
            name=self.fields["name"].GetValue().strip(),
            root=self.root.GetPath().strip(),
            **{k: self.fields[k].GetValue().strip() or DEFAULT_LAYOUT[k] for k in DEFAULT_LAYOUT},
            kicad=self.kicad.GetValue(),
            scope="project" if self.local.GetValue() else "global",
            favorite=self.favorite.GetValue())

    def _commit(self) -> None:
        p = self._read()
        if not p.name:
            p = replace(p, name="MyLib")
        self.cfg.libraries[self.cur] = p
        self.cfg.project_dir = self.project.GetPath().strip()

    def on_project(self):
        self.asked = ""
        if hasattr(self, "problems"):  # not while the window is being built
            self.root.refresh()   # library path relative to the new project
            self._edited()

    def on_project_done(self) -> None:
        """Enter, or another field: the path is complete. One that leads nowhere waits."""
        folder = self.project.GetPath().strip()
        if not self.loading and folder and folder != self.asked and Path(folder).is_dir():
            self.choose_project(folder)

    def choose_project(self, folder: str) -> None:
        """Show the libraries of this project."""
        if folder != self.project.GetPath():
            self.project.SetPath(folder)
        if self._has_others(folder):
            self.asked = folder
            self.window.open_project(folder)
        else:
            self._update_preview()

    def _has_others(self, folder: str) -> bool:
        """This project does not share the libraries that are shown. The first ones, not saved
        yet or set up without a project, are for the project that is chosen with them."""
        cfg = self.session.cfg
        return not same_folder(folder, cfg.project_dir) and (
            cfg.knows_project(folder) or bool(cfg.project_dir and cfg.configured))

    def stay(self) -> None:
        """Back to the project that is open."""
        self.project.SetPath(self.session.cfg.project_dir)

    def on_field(self, _=None):
        # The typed name shows up in the library list right away.
        name = clean_library_name(self.fields["name"].GetValue())
        if name and self.choice.GetString(self.cur) != name:
            self.choice.SetString(self.cur, name)
            self.choice.SetSelection(self.cur)
        self._update_preview()

    def _update_preview(self) -> None:
        tmp = self._read()
        project = self.project.GetPath().strip()
        self._show_layout(tmp)
        self.tree.set("\n".join(layout_tree(tmp, Path(project) if project else None)))
        problems = tmp.problems()
        if project and not any(Path(project).glob("*.kicad_pro")):
            problems.append("no .kicad_pro file in the project folder")
        if tmp.kicad and tmp.scope == "project" and not project:
            problems.append("no project folder: the library cannot be added to the project tables")
        self.problems.set(("⚠ " + " ; ".join(problems)) if problems else "")
        self.problems.Show(bool(problems))
        self.body.Layout()
        self.body.FitInside()
        for w in (self.local, self.glob, self.favorite):
            set_enabled(w, self.kicad.GetValue())
        if hasattr(self, "save_btn"):
            self._edited()

    def _show_layout(self, profile: LibraryProfile) -> None:
        """The paths stay on the screen once they are shown, even if they become usual ones."""
        name = profile.layout_name()
        self.custom = self.custom or not name
        shown = CUSTOM if self.custom else name
        if shown != self.layout.GetStringSelection():
            self.layout.SetStringSelection(shown)
        for control in self.path_controls:
            if control.IsShown() != self.custom:
                control.Show(self.custom)

    def on_layout(self, _) -> None:
        name = self.layout.GetStringSelection()
        self.custom = name == CUSTOM
        for key, value in LAYOUTS.get(name, {}).items():
            self.fields[key].ChangeValue(value)
        self._update_preview()

    def on_choose(self, _):
        self._commit()
        self._load(self.choice.GetSelection())

    def _add(self, profile: LibraryProfile) -> None:
        self._commit()
        names = set(self.cfg.names())
        base, i = profile.name, 2
        while profile.name in names:
            profile = replace(profile, name=f"{base}{i}")
            i += 1
        i = self.edit.add(profile)
        self.choice.Append(profile.name)
        self._load(i)

    def on_new(self, _):
        self._add(LibraryProfile(name="NewLib", root=self._read().root))

    def on_duplicate(self, _):
        self._commit()
        self._add(copy.deepcopy(self._profile()))

    def on_delete(self, _):
        if len(self.cfg.libraries) == 1:       # at least one is needed
            return
        lib = self.edit.original(self.cur)
        if lib is None:                        # a new library has nothing on disk
            self._delete(files_too=False)
            return
        files = ", ".join(lib.display(p) for p in lib.paths() if p.exists()) or "no files"
        self.window.ask(
            f"Delete the library \"{self._profile().name}\"? Its files: {files}.\n"
            f"\"Delete the files too\" moves them to .kimport/trash when you click Save, and "
            f"removes the library from KiCad. A folder used by another library is kept.",
            (("Remove from settings", lambda: self._delete(files_too=False)),
             ("Delete the files too", lambda: self._delete(files_too=True)), ("Cancel", None)))

    def _delete(self, files_too: bool) -> None:
        self.edit.delete(self.cur, files_too)
        self.choice.Delete(self.cur)
        self._load(0)

    # ------------------------------------------------------------ libraries already there
    def open_detect(self) -> None:
        if self._has_others(self.project.GetPath()):
            self.choose_project(self.project.GetPath())
            return
        self._commit()
        libs = [Library(p, self.cfg.project) for p in self.cfg.libraries if p.root]
        self.cover.take(self)
        self._swap(True)
        self.detect.open(self.cfg.project_dir,
                         [norm_path(p) for lib in libs for p in lib.paths()[:2]],
                         [lib.name for lib in libs])

    def close_detect(self) -> None:
        if self.cover.IsShown():
            self._swap(False)

    def _swap(self, detect: bool) -> None:
        self.cover.Show(detect)
        self.main.Show(not detect)
        self.Layout()

    def add_found(self, profiles: List[LibraryProfile]) -> None:
        """Add the libraries found, and show the first one. Nothing is written yet."""
        first = self.edit.add_found(profiles)
        self.choice.Set(self.cfg.names())
        self._load(first)
        self.log.SetValue(f"Added: {', '.join(p.name for p in self.cfg.libraries[first:])}. "
                          "Click Save to keep them.")

    def save(self, move: Optional[Collection[str]] = None,
             then: Callable[[], None] = lambda: None,
             relink: Optional[Collection[str]] = None) -> bool:
        """Check and write the settings, then call ``then``. Returns False if nothing was
        saved, or not yet: a question may wait for its answer (``move``: the libraries whose
        files follow the new layout; ``relink``: those just added whose 3D paths are
        corrected)."""
        if self.window.busy:
            self.log.SetValue("! Not saved: a task is running. Click Save when it has finished.")
            return False
        folder = self.project.GetPath().strip()
        if self._has_others(folder):
            if folder and not Path(folder).is_dir():
                self.log.SetValue(f"✗ Settings not saved: the project folder {folder} was not "
                                  "found.")
            else:
                self.window.open_project(folder)
            return False
        self._commit()
        errors = self.edit.errors()
        if errors:
            self.log.SetValue("✗ Settings not saved:\n" + "\n".join("  ! " + e for e in errors))
            return False
        self.edit.choose_active(self.session.active_name(), fallback=self._profile().name)
        to_move = self.edit.to_move()
        if to_move and move is None:
            self.window.ask(
                f"The layout of {', '.join(to_move)} has changed. Move the existing files to the "
                f"new layout?", (("Move the files", lambda: self.save(to_move, then)),
                                 ("Leave them", lambda: self.save((), then)), ("Cancel", None)))
            return False
        lost = self.edit.to_relink() if relink is None else {}
        if lost:
            what = ", ".join(f"{n} of {name}" for name, n in lost.items())
            self.window.ask(
                f"Some footprints do not find their 3D model from this project: {what}. Correct "
                f"their paths? kimport changes nothing else in these libraries.",
                (("Correct the paths", lambda: self.save(move or (), then, tuple(lost))),
                 ("Leave them", lambda: self.save(move or (), then, ())), ("Cancel", None)))
            return False
        try:
            report = self.edit.apply(move or (), relink or ())
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.log.SetValue(f"✗ Settings not saved: {e}")
            return False
        self.log.SetValue("Settings saved.\n" + report.text)
        self.window.on_settings_saved(report.tables_changed)
        then()
        return True
