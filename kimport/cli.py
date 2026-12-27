"""Command line interface: ``python -m kimport <command>``.

Commands:
  setup     create or edit a library (and the project folder), add it to KiCad
  libs      list the configured libraries
  use       choose the active library
  detect    analyse an archive without writing anything
  import    import one or more archives
  search    find a component by its part number, and import it
  sources   choose where the search looks for components
  list      imported components and the library they are in
  copy      add an imported component to another library
  remove    remove a component from a library
  relink    recompute the 3D paths (relative to the project) of the footprints
  watch     watch the Downloads folder and import new archives
  history   show the import history
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import List, Optional

from kimport import __version__
from kimport.app.config import Config
from kimport.app.finder import Finder
from kimport.files import norm_path
from kimport.importing import catalog, review
from kimport.importing.archive import ArchiveError
from kimport.importing.importer import Importer
from kimport.importing.plan import POLICIES, ImportPlan
from kimport.kicad.env import find_kicad_cli
from kimport.kicad.kicadcli import KicadCli
from kimport.kicad.tables import SCOPES
from kimport.libraries import registration
from kimport.libraries.profile import (DEFAULT_LAYOUT, LibraryProfile, clean_library_name,
                                       display_path)
from kimport.search.found import EASYEDA, KICAD, LIBRARY, SearchError
from kimport.search.sites import SITES
from kimport.standard import engine as standardize
from kimport.standard.rules import BY_ID, Values


def _need(cfg: Config) -> None:
    if not cfg.configured:
        sys.exit("kimport is not configured: run \"python -m kimport setup\" first.")


def _importer(cfg: Config, lib_name: Optional[str] = None) -> Importer:
    _need(cfg)
    exe = find_kicad_cli(cfg.kicad_cli)
    if exe is None:
        print("! kicad-cli not found: legacy/old formats cannot be converted.",
              file=sys.stderr)
    try:
        return Importer(cfg.library(lib_name), KicadCli(exe))
    except KeyError as e:
        sys.exit(str(e))


def cmd_setup(args, cfg: Config) -> int:
    if args.project is not None:
        cfg.project_dir = str(Path(args.project).expanduser().resolve()) if args.project else ""
    old = cfg.profile(args.name) if args.name else cfg.profile()
    prof = replace(old or LibraryProfile(), **({"name": args.name} if args.name else {}))
    if args.root:
        prof.root = str(Path(args.root).expanduser().resolve())
    for key in DEFAULT_LAYOUT:
        if getattr(args, key):
            setattr(prof, key, getattr(args, key))
    if args.scope:
        prof.scope = args.scope
    if args.no_kicad:
        prof.kicad = False
    elif args.scope:
        prof.kicad = True
    if args.no_favorite:
        prof.favorite = False
    if args.policy:
        cfg.policy = args.policy
    if args.kicad_cli:
        cfg.kicad_cli = args.kicad_cli
    problems = prof.problems()
    if problems:
        print("Incomplete configuration:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2
    cfg.set_profile(prof, old.name if old else None)
    cfg.active = prof.name
    path = cfg.save()
    lib = cfg.library()
    lib.ensure()
    print(f"Configuration saved: {path}")
    print(f"Library \"{lib.name}\" in {lib.display(lib.root)}:")
    for p in (lib.sym_file, lib.fp_dir, lib.model_dir):
        print(f"  {p.relative_to(lib.root).as_posix()}")
    print(f"3D paths: {'relative to ' + cfg.project_dir if cfg.project_dir else 'absolute (no project)'}")
    try:
        for item, state in registration.sync_kicad(lib).items():
            print(f"  {item}: {state}")
    except (OSError, ValueError) as e:
        print(f"! Cannot add the library to KiCad: {e}", file=sys.stderr)
        return 1
    return 0


def cmd_libs(args, cfg: Config) -> int:
    print(f"Project: {cfg.project_dir or '(none)'}")
    for p in cfg.libraries:
        mark = "*" if p.name == cfg.active else " "
        where = {"project": "local", "global": "global"}[p.scope] if p.kicad else "not in KiCad"
        print(f"{mark} {p.name:20} {where:13} {display_path(p.root, cfg.project)}")
    return 0


def cmd_use(args, cfg: Config) -> int:
    if args.name not in cfg.names():
        sys.exit(f"unknown library: {args.name} (see \"kimport libs\")")
    cfg.active = args.name
    cfg.save()
    print(f"Active library: {args.name}")
    return 0


def cmd_detect(args, cfg: Config) -> int:
    imp = _importer(cfg)
    rc = 0
    for a in args.archives:
        try:
            plan = imp.analyze(Path(a))
        except (ArchiveError, OSError) as e:
            print(f"{a}: {e}", file=sys.stderr)
            rc = 1
            continue
        try:
            print(plan.summary())
            if plan.source.evidence:
                print("  Evidence: " + "; ".join(plan.source.evidence))
            print()
        finally:
            plan.cleanup()
    return rc


def _apply(imp: Importer, plan: ImportPlan, policy: str) -> bool:
    """Write one plan, through the same code as the window's Review step."""
    plan.resolve(policy)
    staged = review.StagedImport(imp.lib.name, plan, plan.archive.name)
    report = review.apply_changes(imp.lib, imp, [staged], {})
    print(report.text(), file=sys.stderr if report.errors else sys.stdout)
    return not report.errors


def _import_one(imp: Importer, archive: Path, policy: str, dry_run: bool,
                standard: Optional[Values] = None) -> bool:
    try:
        plan = imp.analyze(archive)
    except (ArchiveError, OSError) as e:
        print(f"{archive.name}: {e}", file=sys.stderr)
        return False
    try:
        if standard is not None:
            state = standardize.standardize(plan, standard)
            imp.check_conflicts(plan)
            for f in state.fixes:
                print(f"  {'[x]' if f.applied else '[ ]'} {f.item}: "
                      f"{BY_ID[f.rule].label}: {f.text}"
                      + (f" ({f.note})" if f.note else ""))
            for note in state.notes:
                print(f"  {note}")
        print(plan.summary())
        if dry_run:
            print("(dry run: nothing was written)\n")
            return True
        ok = _apply(imp, plan, policy)
        print()
        return ok
    finally:
        plan.cleanup()


def cmd_import(args, cfg: Config) -> int:
    imp = _importer(cfg, args.lib)
    ok = all([_import_one(imp, Path(a), args.policy or cfg.policy, args.dry_run,
                          cfg.standard(imp.lib.profile) if args.standardize else None)
              for a in args.archives])
    return 0 if ok else 1


def cmd_sources(args, cfg: Config) -> int:
    try:
        for folder in args.add or ():
            path = Path(folder).expanduser().resolve()
            problem = "" if path.exists() else f"{path} was not found"
            if problem or cfg.add_search_folder(str(path)):
                sys.exit(problem or f"{path} is searched already")
        for folder in args.remove or ():
            del cfg.search_folders[_search_folder(cfg, folder)]
        for name in args.on or ():
            cfg.set_source(_search_folder(cfg, name), True)
        for name in args.off or ():
            cfg.set_source(_search_folder(cfg, name), False)
    except KeyError as e:
        sys.exit(f"unknown source: {e.args[0]}")
    if args.add or args.remove or args.on or args.off:
        cfg.save()
    for name, on in ((KICAD, cfg.kicad_search), (EASYEDA, cfg.online_search),
                     *cfg.search_folders.items()):
        print(f"{'on ' if on else 'off'}  {name}")
    return 0


def _search_folder(cfg: Config, name: str) -> str:
    """The source that the user names. A folder can be written in another way."""
    if name in (KICAD, EASYEDA):
        return name
    wanted = norm_path(Path(name).expanduser())
    for folder in cfg.search_folders:
        if norm_path(Path(folder)) == wanted:
            return folder
    raise KeyError(name)


def cmd_search(args, cfg: Config) -> int:
    if args.offline:
        cfg.online_search = False
    finder = Finder(cfg)
    for request, source, job in finder.start(args.text):
        try:
            finder.received(request, source, True, job())
        except (SearchError, OSError) as e:
            finder.received(request, source, False, e)
    if args.get is None:
        for f in finder.results:
            print(f"{f.ident:36} {f.reference:24} {f.origin:28} {f.package:28} {f.description}")
        print(finder.summary())
        for site in SITES:
            print(f"  {site.name}: {site.url(finder.text)}")
        return 0
    found = finder.result(args.get)
    if found is None:
        sys.exit(f"no result {args.get}\n{finder.summary()}")
    if found.source == LIBRARY:
        sys.exit(f"{found.ident} is already in a library: see \"kimport copy\"")
    if finder.needs_converter(found) and not args.converter:
        sys.exit("EasyEDA parts are converted by easyeda2kicad, a separate program (AGPL-3.0): "
                 "add --converter to download it once from PyPI")
    imp = _importer(cfg, args.lib)
    try:
        archive = finder.fetch_job(found, args.converter)()
    except (SearchError, OSError) as e:
        print(f"! {e}", file=sys.stderr)
        return 1
    return 0 if _import_one(imp, archive, args.policy or cfg.policy, args.dry_run,
                            cfg.standard(imp.lib.profile) if args.standardize else None) else 1


def cmd_list(args, cfg: Config) -> int:
    for e in catalog.history_entries(cfg.all_libraries()):
        if args.lib and e.library != args.lib:
            continue
        print(f"{e.date.replace('T', ' ')}  {e.library:14} {e.status:8} {e.reference:24} "
              f"{', '.join(e.component.footprints)}")
    return 0


def _entry(cfg: Config, query: str, lib: Optional[str]) -> catalog.Entry:
    e = catalog.find(catalog.history_entries(cfg.all_libraries()), query, lib)
    if e is None:
        sys.exit(f"no component \"{query}\"" + (f" in {lib}" if lib else ""))
    return e


def cmd_copy(args, cfg: Config) -> int:
    e = _entry(cfg, args.component, args.lib)
    imp, libs = _importer(cfg, args.to), cfg.all_libraries()
    try:
        plan = (catalog.copy_plan(e, imp, libs)
                or catalog.plan_for(catalog.archive_rows([e])[0], imp, libs))
    except (ArchiveError, OSError) as err:
        print(f"! {err}", file=sys.stderr)
        return 1
    try:
        return 0 if _apply(imp, plan, args.policy or cfg.policy) else 1
    finally:
        plan.cleanup()


def cmd_remove(args, cfg: Config) -> int:
    _need(cfg)
    e = _entry(cfg, args.component, args.lib or cfg.active)
    lib = cfg.library(e.library)
    report = review.apply_changes(lib, Importer(lib), [], {"": e.component})
    print(report.text() if report.removed else "Nothing to remove.")
    return 0


def cmd_relink(args, cfg: Config) -> int:
    _need(cfg)
    libs = cfg.all_libraries().values() if args.all else [cfg.library()]
    for lib in libs:
        lib.begin()
        print(f"{lib.name}: {lib.relink_models()} footprint(s) updated")
    return 0


def cmd_watch(args, cfg: Config) -> int:
    from kimport.importing.watcher import DownloadWatcher

    imp = _importer(cfg)
    dirs = args.dir or cfg.watch_dirs
    w = DownloadWatcher([Path(d) for d in dirs], cfg.watch_pattern)
    print(f"Watching: {', '.join(dirs)} (Ctrl+C to stop)")
    try:
        while True:
            for p in w.poll():
                print(f"New archive: {p.name}")
                _import_one(imp, p, args.policy or cfg.policy, args.dry_run)
            time.sleep(1.0)
    except KeyboardInterrupt:
        return 0


def cmd_history(args, cfg: Config) -> int:
    _need(cfg)
    for e in cfg.library(args.lib).history()[-args.n:]:
        dist = f" via {e.get('distributor')}" if e.get("distributor") else ""
        what = e.get("action", "import")
        print(f"{e.get('date')}  {what:7} {e.get('reference', '')}  [{e.get('source', '')}{dist}]  "
              f"{len(e.get('written', e.get('removed', [])))} item(s)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kimport", description="Import components into KiCad")
    p.add_argument("--version", action="version", version=f"kimport {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="create/edit a library and add it to KiCad")
    s.add_argument("--project", help="KiCad project folder (base of relative 3D paths)")
    s.add_argument("--name", help="library name (created if unknown, becomes active)")
    s.add_argument("--root", help="library root folder")
    s.add_argument("--symbols", help=f"symbol file (default {DEFAULT_LAYOUT['symbols']})")
    s.add_argument("--footprints", help=f"footprint folder (default {DEFAULT_LAYOUT['footprints']})")
    s.add_argument("--models", help=f"3D folder (default {DEFAULT_LAYOUT['models']})")
    s.add_argument("--policy", choices=POLICIES, help="conflicts: replace, rename or skip")
    s.add_argument("--kicad-cli", help="path to kicad-cli if not detected")
    s.add_argument("--scope", choices=SCOPES,
                   help="KiCad library tables: project (local, default) or global")
    s.add_argument("--no-kicad", action="store_true", help="do not add the library to KiCad")
    s.add_argument("--no-favorite", action="store_true", help="do not mark it as favorite")
    s.set_defaults(func=cmd_setup)

    sub.add_parser("libs", help="list the libraries").set_defaults(func=cmd_libs)

    u = sub.add_parser("use", help="choose the active library")
    u.add_argument("name")
    u.set_defaults(func=cmd_use)

    d = sub.add_parser("detect", help="analyse archives without writing anything")
    d.add_argument("archives", nargs="+")
    d.set_defaults(func=cmd_detect)

    i = sub.add_parser("import", help="import archives")
    i.add_argument("archives", nargs="+")
    i.add_argument("--lib", help="target library (default: active)")
    i.add_argument("--policy", choices=POLICIES)
    i.add_argument("--dry-run", action="store_true", help="dry run, write nothing")
    i.add_argument("--standardize", action="store_true",
                   help="apply the sure fixes of the Standardize step")
    i.set_defaults(func=cmd_import)

    f = sub.add_parser("search", help="find a component by its part number")
    f.add_argument("text", help="part number, or a part of it")
    f.add_argument("--get", metavar="ID", help="import this result (first column of the list)")
    f.add_argument("--offline", action="store_true", help="do not search EasyEDA / LCSC")
    f.add_argument("--converter", action="store_true",
                   help="agree to download easyeda2kicad, needed for the EasyEDA parts")
    f.add_argument("--lib", help="target library (default: active)")
    f.add_argument("--policy", choices=POLICIES)
    f.add_argument("--dry-run", action="store_true", help="dry run, write nothing")
    f.add_argument("--standardize", action="store_true",
                   help="apply the sure fixes of the Standardize step")
    f.set_defaults(func=cmd_search)

    so = sub.add_parser("sources", help="where the search looks for components")
    so.add_argument("--add", metavar="PATH", action="append",
                    help="search in this folder of KiCad libraries too, or in this .kicad_sym file")
    so.add_argument("--remove", metavar="PATH", action="append",
                    help="no longer search there; the files are not touched")
    so.add_argument("--on", metavar="SOURCE", action="append",
                    help="switch on: kicad, easyeda or a path of the list")
    so.add_argument("--off", metavar="SOURCE", action="append", help="switch off")
    so.set_defaults(func=cmd_sources)

    ls = sub.add_parser("list", help="imported components, by library")
    ls.add_argument("--lib")
    ls.set_defaults(func=cmd_list)

    c = sub.add_parser("copy", help="add a component to another library")
    c.add_argument("component", help="reference, archive or footprint name")
    c.add_argument("--to", required=True, help="target library")
    c.add_argument("--lib", help="source library (default: most recent)")
    c.add_argument("--policy", choices=POLICIES)
    c.set_defaults(func=cmd_copy)

    r = sub.add_parser("remove", help="remove a component from a library")
    r.add_argument("component", help="reference, archive or footprint name")
    r.add_argument("--lib", help="library (default: active)")
    r.set_defaults(func=cmd_remove)

    rl = sub.add_parser("relink", help="project-relative 3D paths for existing footprints")
    rl.add_argument("--all", action="store_true", help="all libraries")
    rl.set_defaults(func=cmd_relink)

    w = sub.add_parser("watch", help="watch a downloads folder")
    w.add_argument("--dir", action="append", help="folder to watch (repeatable)")
    w.add_argument("--policy", choices=POLICIES)
    w.add_argument("--dry-run", action="store_true")
    w.set_defaults(func=cmd_watch)

    h = sub.add_parser("history", help="history of a library")
    h.add_argument("--lib")
    h.add_argument("-n", type=int, default=20)
    h.set_defaults(func=cmd_history)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    for key in ("lib", "to") + (("name",) if args.cmd in ("setup", "use") else ()):
        if getattr(args, key, None):    # libraries are known by their clean name
            setattr(args, key, clean_library_name(getattr(args, key)))
    for stream in (sys.stdout, sys.stderr):   # a console may not know every character
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    cfg = Config.load()
    if cfg.problem:
        print(f"! {cfg.problem}", file=sys.stderr)
    return args.func(args, cfg)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
