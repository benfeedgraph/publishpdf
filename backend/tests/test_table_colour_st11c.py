"""A table's words set in a colour of their own keep it, as on text pages.

A statement prints its current-year column, and the column's name over it, in blue against the
black running text; a group's name in blue bold. The site shows those words as colour spans (the
same rule and the same readable shades as a coloured word in a sentence: own_colour), and leaves a
black, grey or white cell to the site's own text colours. Headings and tiles, which also take
only the PDF's bold, are not given colours by this.
"""

from __future__ import annotations

import re

from app.extraction import layout
from app.extraction.pdf import PageData, Word
from app.extraction.schema_builder import Builder

META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"}
BLUE, BLACK, GREY = 0x1F4E9C, 0x000000, 0x808080


def _w(text, x, y, colour=BLACK, bold=False, size=8.0):
    w = Word(text, (x, y, x + 0.5 * size * len(text), y + size), 1.0, size, bold)
    w.style = (bold, False, colour)
    return w


def _statement():
    """Two years side by side: 2026 in blue, 2025 in black, under the years' names; a blue bold
    group name; a grey footnote mark in a row's name."""
    head = [[layout.TableCell([_w("2026", 300, 80, BLUE, bold=True)]), layout.TableCell([_w("2025", 360, 80)])]]
    rows = [([_w("Unquoted", 40, 100, BLUE, bold=True)], [None, None]),
             ([_w("Gold", 40, 110), _w("Flake", 62, 110)], [[_w("16.00", 300, 110, BLUE)], [_w("16.00", 360, 110)]]),
             ([_w("Technico", 40, 120), _w("#", 80, 120, GREY)], [[_w("31.88", 300, 120, BLUE)], [_w("31.88", 360, 120)]]),
             ([_w("Carried", 40, 130), _w("over", 75, 130)], [[_w("7142.32", 300, 130, BLUE)], [_w("6706.73", 360, 130)]])]
    el = layout.TableEl((40, 78, 400, 140), [330.0, 390.0], head, [[head[0][0].words[0]], [head[0][1].words[0]]], rows)
    # plenty of black running text: black is the document's body colour
    body = [_w(t, 40 + 40 * k, 200) for k, t in enumerate("the company grew across all of its markets this year".split())]
    words = body + [w for c in head[0] for w in c.words] + [w for lab, cells in rows for w in lab + [x for c in cells if c for x in c]]
    return el, Builder(META, [PageData(1, 595, 842, "text_layer", words, "t")])


def test_a_statements_blue_current_year_column_keeps_its_colour():
    el, b = _statement()
    blk = b.table_block(el, 1, "s1", "b1")
    cur = [r for row in blk["rows"] for r in row["cells"][0]["runs"]]
    prev = [r for row in blk["rows"] for r in row["cells"][1]["runs"]]
    assert cur and all(r.get("c") == "#1f4e9c" and r.get("em") for r in cur)
    assert prev and not any("c" in r or "em" in r for r in prev)            # the black column stays plain
    # the column's name over it, and the blue bold group name, too (bold kept as printed)
    assert blk["header_rows"][0][0]["runs"][0] == {**blk["header_rows"][0][0]["runs"][0], "c": "#1f4e9c", "em": True, "b": True}
    assert not any("c" in r for r in blk["header_rows"][0][1]["runs"])
    assert blk["rows"][0]["label"] == [{"t": "Unquoted", "b": True, "em": True, "c": "#1f4e9c"}]
    # a grey mark is a neutral shade: the site's own text colour, no colour span
    assert not any("c" in r for row in blk["rows"] for r in row["label"][1:] if row is not blk["rows"][0])


def test_the_page_shows_the_column_in_its_colour_with_the_themes_readable_shade():
    from app.render import site
    from app.render import theme as theming
    el, b = _statement()
    blk = b.table_block(el, 1, "s1", "b1")
    src = '{% from "_macros.html" import table with context %}{{ table(b, figures, sec, m) }}'
    out = site._ENV.from_string(src).render(b=blk, figures=b.figures, sec={"id": "s1", "heading": None, "type": "other"}, m={})
    assert out.count('<span class="pc" data-pc="#1f4e9c">') == 5     # 3 values, the column name, the group name
    assert re.search(r'<td><span class="pc" data-pc="#1f4e9c"><data value="7142.32"', out)
    assert re.search(r'<td><data value="6706.73"', out)               # 2025 stays plain
    theme, _ = theming.enforce(theming.merge(theming.DEFAULT_THEME, {}))
    css = site.emphasis_css(theme, ["#1f4e9c"])
    assert '.pc[data-pc="#1f4e9c"]{color:' in css and ".doc thead th" in css   # no styling of its own here


def test_headings_and_tiles_still_take_only_the_pdfs_bold():
    _el, b = _statement()
    ws = [_w("Notes", 40, 60, BLUE, bold=True), _w("to", 70, 60, BLUE, bold=True), _w("Accounts", 85, 60, BLUE, bold=True)]
    assert b.emphasised_runs(ws, 1, emphasis=False, section_id="s1", role="heading") == [{"t": "Notes to Accounts", "b": True}]
    # a text passage marks the colour as before
    assert b.emphasised_runs(ws, 1, section_id="s1")[0]["c"] == "#1f4e9c"
