"""Round 11 (sr11c): a digit set lowered into a word ("CO" + lowered "2", "SF" + "6") is the word's
subscript (8a052d5); on the web page the <sub> itself carries the figure, with no element inside it,
so the word reads whole ("CO2", "SF6") to anything reading the page's text by its elements — never
the word "CO" and a number "2" the page doesn't print on its own. Every surface: the document
template's figure macro, the inline runs and the page builder's pieces."""
from __future__ import annotations

import re

from app.render.pages import Piece, _inline
from app.render.site import _ENV, _runs_html


def _macro(f: dict) -> str:
    return _ENV.from_string("{% from '_macros.html' import fig %}CO{{ fig(f) }} emissions").render(f=f)


def test_the_sub_carries_the_figure_and_holds_only_its_digits():
    f = {"id": "p5f15", "kind": "identifier", "raw": "2", "sub": True, "status": "active"}
    out = _macro(f)
    assert re.search(r'CO<sub data-fig="p5f15"[^>]*>2</sub> emissions', out), out
    assert _runs_html([{"t": "Carbon Dioxide (CO"}, {"f": "p5f15"}, {"t": ")"}], {"p5f15": f}) == \
        'Carbon Dioxide (CO<sub data-fig="p5f15">2</sub>)'
    p = Piece(0, 1, 0, 6, 0, "arimo", 400, False, "sans", "6", "p5f18", [])
    assert _inline(p, {"p5f18": {"id": "p5f18", "kind": "identifier", "raw": "6", "sub": True}}) == \
        '<sub data-fig="p5f18">6</sub>'


def test_a_lowered_digit_with_a_value_is_still_one_sub():
    # (a lowered digit read as a number with a value is the word's subscript all the same: no <data>
    # inside it)
    f = {"id": "f9", "kind": "number", "raw": "4", "value": "4", "sub": True, "status": "active"}
    out = _macro(f)
    assert '<sub data-fig="f9"' in out and "<data" not in out


def test_other_figures_render_as_before():
    f = {"id": "f1", "kind": "number", "raw": "53%", "value": "53", "status": "active"}
    assert '<data value="53" data-fig="f1">53%</data>' in _macro(f)
    sup = {"id": "f2", "kind": "identifier", "raw": "1", "sup": True, "status": "active"}
    assert '<sup class="fn-ref"><span data-fig="f2" class="k-identifier">1</span></sup>' in _macro(sup)
