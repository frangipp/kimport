"""First step of the window: the project folder, the libraries (add, delete,
layout) and the KiCad integration of each library.

The page works on a copy of the settings: nothing is written before "Save".
Leaving the page with unsaved changes asks what to do with them.
"""

from __future__ import annotations

import copy
import os
from dataclasses import replace
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import wx

from kimport.config import Config
from kimport.kicad_env import open_project_dir
from kimport.library import DEFAULT_LAYOUT, Library, LibraryProfile, clean_library_name, layout_tree
from ui_common import (Dark, CopyableLines, CopyableText, DropDown, LogView, PathPicker, ask,
                       set_enabled)

# Enter = Cancel: the option that deletes files is never the default choice.
DELETE_DIALOG_STYLE = wx.YES_NO | wx.CANCEL | wx.CANCEL_DEFAULT | wx.ICON_WARNING
TREE_LINES = 10


class LibrariesPage(wx.Panel):
    FIELDS = (("name", "Library name:"),
              ("symbols", "Symbol file:"),
              ("footprints", "Footprint folder:"),
              ("models", "3D model folder:"))

    def __init__(self, parent, cfg: Config, on_saved: Callable[[str, bool], None],
                 on_next: Callable[[], None]):
        super().__init__(parent)
        self.on_saved, self.on_next = on_saved, on_next
        self.loading = False

        # Scrollable body: on a small screen the page scrolls instead of overflowing.
        self.body = wx.ScrolledWindow(self, style=wx.VSCROLL)
        self.body.SetScrollRate(0, self.FromDIP(12))
        inner = wx.BoxSizer(wx.VERTICAL)
        inner.Add(self._project_box(), 0, wx.EXPAND | wx.ALL, 8)
        inner.Add(self._library_box(), 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.body.SetSizer(inner)

        actions = wx.BoxSizer(wx.HORIZONTAL)
        self.save_btn = wx.Button(self, label="Save")
        self.save_btn.Bind(wx.EVT_BUTTON, lambda e: self.save())
        self.revert_btn = wx.Button(self, label="Undo changes")
        self.revert_btn.Bind(wx.EVT_BUTTON, lambda e: self.load(Config.load()))
        actions.Add(self.save_btn, 0, wx.RIGHT, 6)
        actions.Add(self.revert_btn, 0)
        actions.AddStretchSpacer()
        nxt = wx.Button(self, label="Next: Import  →")
        nxt.Bind(wx.EVT_BUTTON, lambda e: self.on_next())
        actions.Add(nxt, 0)

        self.log = LogView(self)
        self.log.SetMinSize(self.FromDIP(wx.Size(-1, 80)))

        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(self.body, 1, wx.EXPAND)
        outer.Add(actions, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        outer.Add(self.log, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(outer)
        self.load(cfg)

    def load(self, cfg: Config) -> None:
        """Show ``cfg`` (a copy of it is edited)."""
        self.loading = True
        self.cfg = copy.deepcopy(cfg)
        self.old_cfg = cfg
        self.tables_changed = False
        # Original profile of each library (None = new), to detect renames and layout
        # changes; and the deletions asked for.
        self.origins: List[Optional[LibraryProfile]] = [copy.deepcopy(p) for p in cfg.libraries]
        self.deleted: List[Tuple[LibraryProfile, bool]] = []
        if not self.cfg.libraries:
            self.cfg.libraries.append(LibraryProfile())
            self.origins.append(None)
        names = self.cfg.names()
        self.cur = names.index(self.cfg.active) if self.cfg.active in names else 0
        if not self.cfg.project_dir:
            detected = open_project_dir()
            if detected:
                self.cfg.project_dir = str(detected)
        self.choice.Set(self.cfg.names())
        self.project.SetPath(self.cfg.project_dir)
        self._load(self.cur)
        self.saved = None if not cfg.configured else self._state()
        self.loading = False
        self._update_buttons()

    def _state(self) -> tuple:
        """What can be changed on the page, to know whether it was."""
        p = self._read()
        libs = list(self.cfg.libraries)
        libs[self.cur] = p
        return (self.project.GetPath().strip(), tuple(repr(x) for x in libs), len(self.deleted))

    @property
    def dirty(self) -> bool:
        return self.saved is None or self._state() != self.saved

    def _update_buttons(self) -> None:
        if self.loading:
            return
        set_enabled(self.save_btn, self.dirty)
        set_enabled(self.revert_btn, self.dirty and self.saved is not None)

    # ------------------------------------------------------------ construction
    def _project_box(self):
        box = wx.StaticBoxSizer(wx.VERTICAL, self.body, "KiCad project")
        sb = box.GetStaticBox()
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.project = PathPicker(sb, on_change=self.on_project)  # the only absolute path
        row.Add(self.project, 1, wx.EXPAND | wx.RIGHT, 6)
        b = wx.Button(sb, label="Project open in KiCad")
        b.Bind(wx.EVT_BUTTON, self.on_detect_project)
        row.Add(b)
        box.Add(row, 0, wx.EXPAND | wx.ALL, 6)
        box.Add(CopyableText(sb, "Folder of the .kicad_pro file. Other paths are relative to it: "
                                 "${KIPRJMOD} is KiCad's project folder variable."),
                0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
        return box

    def _library_box(self):
        box = wx.StaticBoxSizer(wx.VERTICAL, self.body, "Libraries")
        sb = box.GetStaticBox()
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.choice = DropDown(sb)
        self.choice.Bind(wx.EVT_CHOICE, self.on_choose)
        row.Add(self.choice, 1, wx.RIGHT, 6)
        for label, handler in (("New", self.on_new), ("Duplicate", self.on_duplicate),
                               ("Delete", self.on_delete)):
            b = wx.Button(sb, label=label)
            b.Bind(wx.EVT_BUTTON, handler)
            row.Add(b, 0, wx.LEFT, 4)
        box.Add(row, 0, wx.EXPAND | wx.ALL, 6)

        grid = wx.FlexGridSizer(cols=2, vgap=4, hgap=8)
        grid.AddGrowableCol(1)
        self.root = PathPicker(sb, project=lambda: self.project.GetPath(),
                               on_change=self._update_preview)
        self.fields: Dict[str, wx.TextCtrl] = {}
        for key, label in self.FIELDS:
            if key == "symbols":  # the root folder comes right after the name
                grid.Add(wx.StaticText(sb, label="Root folder:"), 0, wx.ALIGN_CENTER_VERTICAL)
                grid.Add(self.root, 1, wx.EXPAND)
            grid.Add(wx.StaticText(sb, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
            t = wx.TextCtrl(sb)
            t.Bind(wx.EVT_TEXT, self.on_field)
            if key != "name":
                t.SetHint(DEFAULT_LAYOUT[key])
                t.SetToolTip("{name} is replaced by the library name. Paths are relative "
                             "to the root folder.")
            self.fields[key] = t
            grid.Add(t, 1, wx.EXPAND)
        box.Add(grid, 0, wx.EXPAND | wx.ALL, 6)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.tree = CopyableLines(sb, TREE_LINES, mono=True, fit=True)
        row.Add(self.tree, 1, wx.EXPAND)
        b = wx.Button(sb, label="Default layout")
        b.Bind(wx.EVT_BUTTON, self.on_default_layout)
        row.Add(b, 0, wx.LEFT | wx.ALIGN_TOP, 6)
        box.Add(row, 0, wx.EXPAND | wx.ALL, 6)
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
        self._update_preview()

    def _read(self) -> LibraryProfile:
        """Profile as typed in the fields."""
        return LibraryProfile(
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
        if hasattr(self, "problems"):  # not while the window is being built
            self.root.refresh()   # library path relative to the new project
            self._update_buttons()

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
            w.Enable(self.kicad.GetValue())
        if hasattr(self, "save_btn"):
            self._update_buttons()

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
        self.cfg.libraries.append(profile)
        self.origins.append(None)
        self.choice.Append(profile.name)
        self._load(len(self.cfg.libraries) - 1)

    def on_new(self, _):
        self._add(LibraryProfile(name="NewLib", root=self._profile().root))

    def on_duplicate(self, _):
        self._commit()
        self._add(copy.deepcopy(self._profile()))

    def on_delete(self, _):
        if len(self.cfg.libraries) == 1:
            wx.MessageBox("At least one library is needed.", "kimport", parent=self)
            return
        name = self._profile().name
        origin = self.origins[self.cur]
        if origin is not None:  # a new library has nothing on disk
            lib = Library(origin, self.old_cfg.project)
            files = [p for p in (lib.sym_file, lib.fp_dir, lib.model_dir) if p.exists()]
            listing = "\n".join(f"  {lib.display(p)}" for p in files) or "  (no files)"
            dlg = wx.MessageDialog(
                self, f"Delete the library \"{name}\"?\n\nLibrary files:\n{listing}\n\n"
                      f"With \"Delete the files too\", they are moved to .kimport/trash when you "
                      f"click Save, and the library is removed from KiCad. A folder used by "
                      f"another library is kept.", "Delete a library", DELETE_DIALOG_STYLE)
            dlg.SetYesNoCancelLabels("Remove from settings", "Delete the files too", "Cancel")
            answer = dlg.ShowModal()
            dlg.Destroy()
            if answer == wx.ID_CANCEL:
                return
            self.deleted.append((origin, answer == wx.ID_NO))
        del self.cfg.libraries[self.cur]
        del self.origins[self.cur]
        self.choice.Delete(self.cur)
        self._load(0)
        self._update_buttons()

    def on_default_layout(self, _):
        for key, value in DEFAULT_LAYOUT.items():
            self.fields[key].ChangeValue(value)
        self._update_preview()

    def on_detect_project(self, _):
        found = open_project_dir()
        if found:
            self.project.SetPath(str(found))
            self._update_preview()
        else:
            wx.MessageBox("No open project found (KiCad must be running, with the API "
                          "enabled and kicad-python installed). Choose the folder manually.",
                          "kimport", parent=self)

    def save(self, active: Optional[str] = None) -> bool:
        """Check and write the settings. ``active``: the library chosen in the band
        (kept if it still exists). Returns False if nothing was saved."""
        if not self.validate(active):
            return False
        try:
            msg = self.apply()
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.log.SetValue(f"✗ Settings not saved: {e}")
            return False
        self.log.SetValue("Settings saved.\n" + msg)
        changed = self.tables_changed
        self.on_saved(msg, changed)
        return True

    def validate(self, active: Optional[str] = None) -> bool:
        self._commit()
        errors = []
        names = [p.name for p in self.cfg.libraries]
        for p in self.cfg.libraries:
            errors += [f"{p.name}: {x}" for x in p.problems()]
            if p.kicad and p.scope == "project" and not self.cfg.project_dir:
                errors.append(f"{p.name}: choose the project folder, or the Global option")
        if len(set(n.lower() for n in names)) != len(names):
            errors.append("two libraries have the same name")
        if errors:
            self.log.SetValue("✗ Settings not saved:\n" + "\n".join("  ! " + e for e in errors))
            wx.MessageBox("\n".join(errors), "Incomplete settings", wx.ICON_WARNING, self)
            return False
        if active in names:
            self.cfg.active = active
        if self.cfg.active not in names:
            self.cfg.active = self._profile().name
        return True

    # ------------------------------------------------------------ applying
    def apply(self) -> str:
        """Save the settings: deletions, file moves (after confirmation), KiCad
        integration, 3D paths. Returns a report."""
        report: List[str] = []
        old_project = self.old_cfg.project
        remaining = list(self.cfg.all_libraries().values())
        for origin, wipe in self.deleted:
            if not wipe:
                report.append(f"{origin.name}: removed from settings (files kept)")
                continue
            old = Library(origin, old_project)
            for scope in ("project", "global"):
                try:
                    old.unregister(scope)
                except (OSError, ValueError):
                    pass
            gone = old.delete_files(keep=remaining)
            report.append(f"{origin.name}: deleted ({len(gone)} file(s)/folder(s) moved to "
                          f"{old.display(old.meta_dir / 'trash')}, removed from KiCad)")
            self.tables_changed = True
        for prof, origin in zip(self.cfg.libraries, self.origins):
            if origin is None or origin == prof:
                continue
            new = Library(prof, self.cfg.project)
            old = Library(origin, old_project)
            moved = any(a.exists() and _differs(a, b) for a, b in (
                (old.sym_file, new.sym_file), (old.fp_dir, new.fp_dir),
                (old.model_dir, new.model_dir)))
            if moved and ask(self, f"The layout of \"{prof.name}\" has changed.\n\nMove the "
                                   f"existing files to the new layout?", "kimport",
                             yes="Move the files", no="Leave them"):
                old.relocate(new)
                report.append(f"{prof.name}: files moved to the new layout")
            if old.name != new.name:  # remove the old entry from the tables
                for scope in ("project", "global"):
                    try:
                        new.unregister(scope, name=old.name)
                    except (OSError, ValueError):
                        pass
        self.cfg.save()
        for lib in self.cfg.all_libraries().values():
            lib.ensure()
            try:
                changes = {k: v for k, v in lib.sync_kicad().items()
                           if v not in ("already present", "no")}
            except (OSError, ValueError) as e:
                changes = {"KiCad": f"not added ({e})"}
            if changes:
                report.append(f"{lib.name}: " + ", ".join(f"{k} {v}" for k, v in changes.items()))
                self.tables_changed = True
            lib.begin()
            n = lib.relink_models()  # 3D paths relative to the (current) project
            if n:
                report.append(f"{lib.name}: {n} 3D path(s) updated")
        return "\n".join(report) or "No change."


def _differs(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) != os.path.normcase(os.path.abspath(b))
