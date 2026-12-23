"""Reading and writing S-expressions."""

import fixtures as fx
from kimport.kicad.sexpr import QStr, dumps, parse


def test_sexpr_roundtrip_is_lossless():
    text = fx.sym("A", "L:F") + ""
    tree = parse(text)
    again = parse(dumps(tree))
    assert again == tree
    # Numbers stay identical strings (no conversion to float).
    assert "0.762" in dumps(tree)


def test_sexpr_quotes_and_escapes():
    tree = parse('(a "x \\"y\\"" b "" "multi\\nline")')
    assert tree == ["a", 'x "y"', "b", "", "multi\nline"]
    assert isinstance(tree[1], QStr) and not isinstance(tree[2], QStr)
    assert parse(dumps(tree)) == tree
