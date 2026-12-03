"""Words the PDF sets in a colour of their own ("19%" in blue in black text, a title line in yellow)
keep that colour on the web page, as a readable shade of it for the site's theme; neutral
shades (grey, white) are left to the site's own text colours."""
import json
import re

import jsonschema
import pytest

from app.extraction.jsonschema_check import SCHEMA_PATH
from app.extraction.pdf import PageData, Word
from app.extraction.schema_builder import Builder
from app.render import elements, site, theme as theming
from app.render.pages import Piece

W, H, BODY = 960, 540, 18


def word(text, x, y, colour=0, bold=False):
    w = Word(text, (x, y, x + 0.55 * BODY * len(text), y + BODY), 1.0, BODY, bold)
    w.style = (bold, False, colour)
    return w


def builder(words):
    # plenty of black running text on the page: black is the document's body colour
    filler = [word(t, 40 + 60 * k, 400) for k, t in enumerate("the business grew across all of its markets".split())]
    return Builder({"reporting_unit_canonical": "crore", "currency": "INR"},
                   [PageData(1, W, H, "text_layer", words + filler, "usable text layer")])


def render(b, runs):
    tpl = site._ENV.from_string('{% import "_macros.html" as m %}{{ m.runs(rs, figs) }}')
    return tpl.render(rs=runs, figs=b.figures)


def test_a_blue_number_in_black_text_keeps_its_colour_as_a_colour_span():
    ws = [word("Revenue", 40, 100), word("up", 120, 100), word("19%", 150, 100, colour=0x0000FF),
          word("YoY", 200, 100)]
    b = builder(ws)
    runs = b.emphasised_runs(ws, 1, section_id="s1")
    fig = next(r for r in runs if "f" in r)
    assert fig["c"] == "#0000ff" and fig["em"] is True
    assert all("c" not in r for r in runs if "t" in r)
    defs = json.loads(SCHEMA_PATH.read_text())["$defs"]
    jsonschema.validate(runs, {"$defs": defs, "$ref": "#/$defs/runs"})
    out = render(b, runs)
    assert re.search(r'<span class="pc" data-pc="#0000ff"><data[^>]*>19%?</data>%?</span>', out) or \
        '<span class="pc" data-pc="#0000ff">' in out
    assert "style=" not in out and "<strong>" not in out      # no raw colour; not made bold


def test_a_passage_wholly_in_a_colour_of_its_own_keeps_it():
    ws = [word("Heightened", 40, 60, colour=0xFFFF00, bold=True), word("Uncertainty", 150, 60, colour=0xFFFF00, bold=True)]
    b = builder(ws)
    runs = b.emphasised_runs(ws, 1, section_id="s1")
    assert runs == [{"t": "Heightened Uncertainty", "b": True, "em": True, "c": "#ffff00"}]


@pytest.mark.parametrize("colour", [0x404040, 0x999999, 0xFFFFFF, 0x0A0A0A])
def test_neutral_shades_are_no_colour_of_their_own(colour):
    ws = [word("Revenue", 40, 100), word("grew", 120, 100, colour=colour)]
    runs = builder(ws).emphasised_runs(ws, 1, section_id="s1")
    assert all("c" not in r for r in runs)


def test_a_rebuilt_page_marks_coloured_words_and_keeps_bold_apart():
    ps = [Piece(10, 60, 20, 12, 0, "c", 400, False, "f", "Revenue"),
          Piece(64, 90, 20, 12, 0x0000FF, "c", 700, False, "f", "19%"),
          Piece(94, 120, 20, 12, 0x0000FF, "c", 700, False, "f", "YoY")]
    out = elements._join(ps, {}, bold=False, color=0, italic=False, body=0)
    assert out == 'Revenue <span class="pc" data-pc="#0000ff"><strong>19%</strong> <strong>YoY</strong></span>' or \
        out == 'Revenue <span class="pc" data-pc="#0000ff"><strong>19% YoY</strong></span>'
    # grey against black: no colour span (the old rule: shown bold)
    grey = [Piece(10, 60, 20, 12, 0, "c", 400, False, "f", "Revenue"), Piece(64, 90, 20, 12, 0x777777, "c", 400, False, "f", "up")]
    assert "pc" not in elements._join(grey, {}, bold=False, color=0, italic=False, body=0)


THEMES = [{}, {"colors": {"primary": "#FFFF66", "secondary": "#FFE082", "background": "#101418", "surface": "#1B2026",
                          "text": "#333333", "muted": "#444444", "header_bg": "#101418", "header_text": "#222222"}},
          {"colors": {"primary": "#E8473F", "secondary": "#B71C1C"}}]


@pytest.mark.parametrize("raw", THEMES)
@pytest.mark.parametrize("pdf_colour", ["#0000ff", "#ffff00", "#00b050", "#c00000"])
def test_each_pdf_colour_is_drawn_in_a_shade_that_reads_where_it_sits(raw, pdf_colour):
    t, _ = theming.enforce(theming.validate(raw))
    page, bar, deep = theming.emphasis_colors(t, [pdf_colour])[pdf_colour]
    d = {k: v[0] for k, v in theming.page_colors(t).items()}
    for bg in theming.page_surfaces(t["colors"]):
        assert theming.contrast(page, bg) >= 4.5
    for bg in (t["colors"]["primary"], d["primary-hover"]):
        assert theming.contrast(theming._over(bar, bg, theming.NAV_OPACITY), bg) >= 4.5
    assert theming.contrast(deep, d["primary-deep"]) >= 4.5
    html_ = f'<style>a{{}}</style><p><span class="pc" data-pc="{pdf_colour}">19%</span></p>'.encode()
    css = site._with_emphasis_css(html_, t).decode()
    assert f'<style>.pc[data-pc="{pdf_colour}"]{{color:{page}}}' in css and css.count("</style>") == 2
    assert site._with_emphasis_css(b"<style></style><p>plain</p>", t) == b"<style></style><p>plain</p>"
