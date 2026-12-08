"""The web page's weight follows the PDF: a word the PDF sets bold is bold on the web page (in a
sentence, a heading, a table cell, a tile), a word the PDF sets in a regular weight is never made
bold by the site (no heading, label, table row or colour of its own is bold on the site's say)."""
import re

from app.extraction.pdf import PageData, Word
from app.extraction.schema_builder import Builder
from app.render import elements, site
from app.render.pages import Piece

W, H, BODY = 960, 540, 18


def word(text, x, y, bold=False, colour=0):
    w = Word(text, (x, y, x + 0.55 * BODY * len(text), y + BODY), 1.0, BODY, bold)
    w.style = (bold, False, colour)
    return w


def builder(words, body_bold=False):
    filler = [word(t, 40 + 60 * k, 400, bold=body_bold) for k, t in enumerate("the business grew across all of its markets".split())]
    return Builder({"reporting_unit_canonical": "crore", "currency": "INR"},
                   [PageData(1, W, H, "text_layer", words + filler, "usable text layer")])


def render(b, runs):
    return site._ENV.from_string('{% import "_macros.html" as m %}{{ m.runs(rs, figs) }}').render(rs=runs, figs=b.figures)


def test_a_bold_span_is_strong_and_a_plain_one_is_not():
    ws = [word("Revenue", 40, 100), word("grew", 120, 100, bold=True), word("strongly", 180, 100)]
    b = builder(ws)
    out = render(b, b.emphasised_runs(ws, 1, section_id="s1"))
    assert out == "Revenue <strong>grew</strong> strongly"


def test_a_passage_set_wholly_bold_stays_bold_even_in_a_bold_bodied_document():
    ws = [word("Key", 40, 100, bold=True), word("highlights", 90, 100, bold=True)]
    b = builder(ws, body_bold=True)
    assert render(b, b.emphasised_runs(ws, 1, section_id="s1")) == "<strong>Key highlights</strong>"


def test_a_bold_table_cell_keeps_its_bold_and_a_plain_one_stays_plain():
    ws = [word("Total", 40, 100, bold=True)]
    b = builder(ws)
    assert render(b, b.emphasised_runs(ws, 1, tok={"table_cell": True}, emphasis=False, section_id="s1")) == \
        "<strong>Total</strong>"
    ws = [word("Other", 40, 100, colour=0x0000FF)]
    b = builder(ws)
    assert render(b, b.emphasised_runs(ws, 1, tok={"table_cell": True}, emphasis=False, section_id="s1")) == "Other"


def test_a_table_row_is_never_bold_for_its_name():
    tpl = site._ENV.get_template("_macros.html").module
    block = {"id": "b1", "rows": [{"label": [{"t": "Total income"}], "label_text": "Total income",
                                   "cells": [{"runs": [{"t": "12"}]}]}],
             "header_rows": [], "columns": [{"label": "FY26"}], "unit": "crore"}
    out = str(tpl.table(block, {}, {"heading": None}, None))
    assert "data-emph" not in out and "<strong>" not in out


def test_rebuilt_page_pieces_are_bold_exactly_where_the_pdf_sets_them():
    ps = [Piece(10, 100, 20, 12, 0, "c", 700, False, "f", "Segment Revenue"),
          Piece(102, 140, 20, 12, 0x808080, "c", 400, False, "f", "grew")]
    # a block whose type is bold: its bold words are still bold (never left to the heading's weight)
    assert elements._join(ps, {}, bold=True, color=0, italic=False) == "<strong>Segment Revenue</strong> grew"
    # another (neutral) shade is not made bold
    assert "<strong>" not in elements._join(ps[1:], {}, bold=False, color=0, italic=False)


def test_generated_headings_tiles_and_tables_take_no_weight_of_their_own():
    css = site.BASE_CSS + site.WEB_CSS
    reset = re.search(r":is\(([^)]*)\)\{font-weight:400\}", css)
    assert reset and {".doc-sec", ".ai-page", ".web-sec-title", ".kf-value", ".kf-label"} <= set(reset.group(1).split(","))
    assert re.search(r":is\([^)]*\) :not\(strong,b[^)]*\)\{font-weight:inherit\}", css)
    # rules more specific than the reset never set a weight on PDF text
    for sel in ("tr.grp th{", "tbody th.rgroup{", ".ai-page .tv{", ".ai-stat data,.ai-stat time{"):
        rule = css[css.index(sel):css.index("}", css.index(sel))]
        assert "font-weight" not in rule, sel
    assert "data-emph" not in site.BASE_CSS + css
