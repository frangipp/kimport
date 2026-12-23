"""Search by part number: the sources, and the archives made from their results."""

import hashlib
import json

import pytest

import fixtures as fx
from kimport import cli
from kimport.app import finder as finder_module
from kimport.app.config import Config
from kimport.app.finder import Finder
from kimport.importing.importer import import_archive
from kimport.importing.reader import read_archive
from kimport.kicad import items as ki
from kimport.kicad.kicadcli import KicadCli
from kimport.libraries.profile import LibraryProfile
from kimport.search import converter, sites, web
from kimport.search.easyeda import EasyEda
from kimport.search.found import EASYEDA, Found, SearchError, best
from kimport.search.kicad_libs import KicadLibraries
from kimport.search.own import OwnLibraries
from kimport.search.sites import SITES


@pytest.fixture
def kicad(tmp_path):
    return KicadLibraries(fx.kicad_libraries(tmp_path / "kicad" / "share" / "kicad"))


@pytest.fixture
def online(monkeypatch):
    """EasyEDA and PyPI, without the internet. ``answers``: what EasyEDA says."""
    wheel, answers = fx.fake_converter(), [fx.easyeda_answer(fx.easyeda_part())]
    monkeypatch.setattr(converter, "SHA256", hashlib.sha256(wheel).hexdigest())
    monkeypatch.setattr(web, "fetch", lambda url, form=None: wheel if url == converter.URL
                        else json.dumps(answers[0]).encode())
    return answers


def test_the_exact_part_number_comes_first():
    found = [Found(EASYEDA, str(i), name) for i, name in enumerate(
        ("XNE555P", "NE555PWR", "NE-555P", "NE555P-TR"))]
    assert [f.reference for f in best("ne555p", found)] == [
        "NE-555P", "NE555P-TR", "NE555PWR", "XNE555P"]


def test_kicad_libraries(kicad, tmp_path):
    (found,) = kicad.search("ne555")                   # dashes and slashes do not matter
    assert (found.ident, found.package) == ("Timer:NE-555/P", "SOIC-8")
    assert found.description == 'Timer, "classic" one'
    assert found.datasheet == "https://example.com/555.pdf"
    assert kicad.search("--") == []

    plan = read_archive(kicad.fetch(found, tmp_path / "out"), KicadCli(None))
    try:
        # The slash cannot be in the name of a file, but the part number keeps it.
        assert (plan.reference, plan.source.source) == ("NE-555/P", "kicad")
        (symbol,), (footprint,) = plan.symbols, plan.footprints
        assert symbol.footprint == "SOIC-8" and footprint.model.name == "SOIC-8.step"
        assert ki.symbol_extends(symbol.node) is None  # has the drawing of its parent
        assert ki.find_all(symbol.node, "symbol")[0][1] == "NE-555_P_1_1"
        assert ki.get_property(symbol.node, "Datasheet") == "https://example.com/555.pdf"
        assert plan.warnings == []
    finally:
        plan.cleanup()


def test_kicad_symbol_without_footprint_nor_model(kicad, tmp_path):
    (base,) = kicad.search("BASE")
    plan = read_archive(kicad.fetch(base, tmp_path), KicadCli(None))
    assert plan.footprints == [] and "no footprint" in plan.warnings[0]
    plan.cleanup()
    next(kicad.models.rglob("*.step")).unlink()
    plan = read_archive(kicad.fetch(kicad.search("NE555")[0], tmp_path), KicadCli(None))
    assert plan.footprints and "3D model is not installed" in plan.warnings[0]
    plan.cleanup()


def test_own_libraries(lib, tmp_path):
    import_archive(fx.generic(tmp_path), lib)
    own = OwnLibraries({lib.name: lib})
    (found,) = own.search("mypart")
    assert (found.origin, found.contents) == ("MyLib", "symbol, footprint")
    comp = own.component(found)
    assert (comp.symbols, comp.footprints) == (["MYPART"], ["SOT-23-3"])


def test_easyeda(online, tmp_path):
    source = EasyEda(tmp_path / "tools")
    online[0] = fx.easyeda_answer(
        fx.easyeda_part(), fx.easyeda_part("C1", "LM358"), {"title": "no number"}, None,
        fx.easyeda_part("../evil", "NE555X"),
        fx.easyeda_part("C2", "NE555-X", Manufacturer="null"))
    found, other = source.search("NE555")
    assert other.manufacturer == ""
    assert (found.ident, found.manufacturer, found.package) == ("C7593", "TI", "DIP-8")
    assert (found.description, found.page) == (
        "Timer", "https://www.lcsc.com/product-detail/C7593.html")
    assert [f.reference for f in source.search("c7593")] == ["NE555P"]

    source.converter.install()
    plan = read_archive(source.fetch(found, tmp_path / "out"), KicadCli(None))
    assert (plan.reference, plan.source.display) == ("NE555P", "EasyEDA / LCSC (lcsc)")
    assert plan.footprints[0].model.name == "DIP-8.step"
    assert "compare the pins" in plan.warnings[0]
    plan.cleanup()
    with pytest.raises(SearchError, match="C404: .*Failed to fetch"):
        source.fetch(Found(EASYEDA, "C404", "X"), tmp_path / "out")


@pytest.mark.parametrize("answer", [None, [], {}, {"result": None}, {"result": {"lists": 3}}])
def test_unexpected_answer_of_easyeda(online, tmp_path, answer):
    online[0] = answer
    with pytest.raises(SearchError, match="may have changed"):
        EasyEda(tmp_path).search("NE555")


def test_the_converter_must_be_the_expected_file(online, tmp_path, monkeypatch):
    monkeypatch.setattr(converter, "SHA256", "0" * 64)
    tool = converter.Converter(tmp_path / "tools")
    with pytest.raises(SearchError, match="not the expected one"):
        tool.install()
    assert not tool.installed and not (tmp_path / "tools").exists()


def test_an_archive_cannot_invent_its_source(tmp_path):
    for i, text in enumerate(("{", "[]", '{"source": "me", "reference": "X"}',
                              '{"source": "kicad", "reference": 3}')):
        path = fx._zip(tmp_path / f"part{i}.zip", {
            "kimport-origin.json": text, "A.kicad_mod": fx.fp("A")})
        plan = read_archive(path, KicadCli(None))
        assert (plan.reference, plan.source.source) == (f"part{i}", "generic")
        plan.cleanup()


def test_a_library_is_shown_in_its_folder_not_opened(tmp_path, monkeypatch):
    path = tmp_path / "my lib.kicad_sym"
    assert not sites.open_page(str(path))
    path.write_text("")
    started = []
    monkeypatch.setattr(sites.subprocess, "Popen", started.append)
    for system, command in (("Windows", f'explorer /select,"{path}"'),
                            ("Darwin", ["open", "-R", str(path)]),
                            ("Linux", ["xdg-open", str(tmp_path)])):
        monkeypatch.setattr(sites.platform, "system", lambda system=system: system)
        assert sites.open_page(str(path)) and started.pop() == command


def test_addresses_of_the_sites():
    assert [s.name for s in SITES] == ["SnapMagic", "Ultra Librarian", "SamacSys", "Mouser"]
    assert SITES[0].url(" A/B 1&2 ") == "https://www.snapeda.com/search/?q=A%2FB%201%262"
    with pytest.raises(SearchError, match="no internet"):
        web.fetch(SITES[0].url("x"))


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicadcfg"))
    monkeypatch.setenv("KIMPORT_CONFIG", str(tmp_path / "settings" / "config.json"))
    monkeypatch.setattr(finder_module, "find_kicad_cli", lambda path: None)
    monkeypatch.setattr(cli, "find_kicad_cli", lambda path: None)
    (tmp_path / "project").mkdir()
    cfg = Config(project_dir=str(tmp_path / "project"))
    cfg.set_profile(LibraryProfile("A", str(tmp_path / "A")))
    cfg.save()
    return cfg


def test_finder(settings, online):
    finder = Finder(settings)
    old = finder.start("NE555")
    jobs = finder.start("NE555P")
    assert finder.waiting == ["Your libraries", "EasyEDA / LCSC"]
    assert not finder.received(*old[1][:2], True, [])  # an older search
    assert finder.summary() == ("Searching for NE555P…  0 results so far\n"
                                "Your libraries: searching…    EasyEDA / LCSC: searching…")
    for request, source, job in jobs:
        assert finder.received(request, source, True, job())
    assert finder.summary() == ("Search finished: 1 result for NE555P\n"
                                "Your libraries: ✓ 0    EasyEDA / LCSC: ✓ 1")
    (found,) = finder.results
    assert finder.needs_converter(found)
    archive = finder.fetch_job(found, install=True)()
    assert archive.name == "LCSC_C7593_NE555P.zip" and not finder.needs_converter(found)

    settings.online_search = False
    ((request, source, _),) = finder.start("NE555P")
    finder.received(request, source, False, SearchError("broken"))
    assert "Your libraries: ⚠ broken" in finder.summary()
    assert finder.start("  ") == []


def test_command_line(settings, online, capsys):
    assert cli.main(["search", "NE555P"]) == 0
    assert "C7593" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="--converter"):
        cli.main(["search", "NE555P", "--get", "C7593"])
    assert cli.main(["search", "NE555P", "--get", "c7593", "--converter"]) == 0
    assert settings.library("A").symbol_names() == ["NE555P"]
    with pytest.raises(SystemExit, match="kimport copy"):
        cli.main(["search", "NE555P", "--get", "A:NE555P"])
    with pytest.raises(SystemExit, match="no result"):
        cli.main(["search", "NE555P", "--offline", "--get", "C7593"])
