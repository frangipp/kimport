"""Search in the libraries of the user. Such a component is not made into an archive: it is
copied from one library to another (see ``Importer.plan_from_library``)."""

from __future__ import annotations

from typing import Dict, List

from kimport.kicad import items as ki
from kimport.kicad.sexpr import SExprError
from kimport.libraries.library import Component, Library
from kimport.search.found import LIBRARY, Found, SearchError, best, matches


class OwnLibraries:
    label = "Your libraries"

    def __init__(self, libraries: Dict[str, Library]):
        self.libraries = libraries

    def search(self, text: str) -> List[Found]:
        out = []
        for lib in self.libraries.values():
            try:
                symbols = ki.top_symbols(lib.load_symbols()) if lib.sym_file.exists() else []
            except (OSError, ValueError, SExprError) as e:
                raise SearchError(f"{lib.name} is unreadable: {e}") from e
            footprints = set(lib.footprint_names())
            for node in symbols:
                name = ki.symbol_name(node)
                if not matches(text, name):
                    continue
                props = ki.properties(node)
                package = props.get("Footprint", "").split(":", 1)[-1]
                out.append(Found(
                    LIBRARY, f"{lib.name}:{name}", name, origin=lib.name, package=package,
                    description=props.get("Description") or props.get("ki_description") or "",
                    datasheet=props.get("Datasheet", ""), page=str(lib.sym_file),
                    contents="symbol, footprint" if package in footprints else "symbol"))
        return best(text, out)

    def component(self, found: Found) -> Component:
        """The items of a result, in its library."""
        lib, name = self.libraries[found.origin], found.ident.split(":", 1)[1]
        comp = Component(symbols=[name])
        if found.package in lib.footprint_names():
            comp.footprints.append(found.package)
        return comp
