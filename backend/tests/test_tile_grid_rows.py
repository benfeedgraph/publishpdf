"""A grid of tiles on a slide (three columns, three rows, each tile a figure and its label:
"69,446 cr. FY24 Gross Revenue" | "24,479 cr. FY24 EBITDA" | "12 Future-ready Businesses", then
the next row's) is read row by row on the web page, one card a tile, as the grid is — not one card
per column, which reads each column down all three rows (web_layout._tile_rows). Columns headed by
a title over their points stay one card each. Web elements only: no PDF, no database."""
from __future__ import annotations

from app.render import web_layout
from app.render.elements import Element


def t(i, x, y, text, size=20.0, h=50):
    return Element(i, "text", (x, y, x + 170, y + h), text=text, html=text, size=size)


def _cards(els):
    secs, _ = web_layout.auto_layout(els)
    return [c for s in secs if s["type"] == "cards" for c in s["cards"]]


def test_a_grid_of_tiles_reads_row_by_row_one_card_a_tile():
    rows = [["69,446 cr. FY24 Gross Revenue", "24,479 cr. FY24 EBITDA Margins @ 38%", "12 Future-ready Businesses"],
            ["25+ World-class Mother Brands in FMCG", "Consistently in the Top League", "Amongst Top 3 Contribution"],
            ["60 lakh Sustainable livelihoods supported", "World-class Talent", "Global exemplar In Sustainability"]]
    els = [t(f"t{r}{c}", 112 + 320 * c, 110 + 160 * r, rows[r][c]) for r in range(3) for c in range(3)]
    cards = _cards(els)
    assert [c["body"] + c["title"] for c in cards] == [[f"t{r}{c}"] for r in range(3) for c in range(3)]


def test_columns_headed_by_titles_stay_one_card_each():
    els = []
    for c, head in enumerate(["Brand building", "Sourcing", "Innovation"]):
        els.append(t(f"h{c}", 112 + 320 * c, 110, head, size=30.0, h=34))
        els += [t(f"b{c}{r}", 112 + 320 * c, 170 + 70 * r, f"A point about {head.lower()} number {r} here", size=14.0, h=40)
                for r in range(2)]
    cards = _cards(els)
    assert len(cards) == 3 and [c["title"] for c in cards] == [["h0"], ["h1"], ["h2"]]
