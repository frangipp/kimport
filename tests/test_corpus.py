"""Tests on a corpus of real archives (not versioned).

Put your archives in tests/corpus/<source>/*.zip (more folders above are fine), where
<source> is samacsys,
ultralibrarian, snapeda, octopart, easyeda or generic. Each archive must be
recognised with the right source and give at least one symbol or footprint.
Without a corpus, these tests are skipped.
"""

from pathlib import Path

import pytest

from kimport.importing.importer import Importer
from kimport.libraries.library import Library
from kimport.libraries.profile import LibraryProfile

CORPUS = Path(__file__).resolve().parent / "corpus"
ARCHIVES = sorted(CORPUS.glob("**/*.zip")) if CORPUS.is_dir() else []


@pytest.mark.skipif(not ARCHIVES, reason="no corpus in tests/corpus/")
@pytest.mark.parametrize("archive", ARCHIVES, ids=[a.parent.name + "/" + a.name for a in ARCHIVES])
def test_corpus_archive(archive, tmp_path):
    lib = Library(LibraryProfile("Corpus", str(tmp_path / "lib")))
    plan = Importer(lib).analyze(archive)
    try:
        assert plan.source.source == archive.parent.name, plan.source.evidence
        assert plan.symbols or plan.footprints
        for s in plan.symbols:
            if not s.footprint and plan.footprints:
                pytest.fail(f"{s.name} has no footprint: {plan.warnings}")
    finally:
        plan.cleanup()
