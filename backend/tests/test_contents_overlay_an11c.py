"""A contents page shown as a cut-out: its page numbers are read with their entries, row by row,
never all the entries first and all the numbers after them. The numbers' column is a table's
column even where an entry runs to two lines with its number centred between them, the list opens
under its title, and the last entries have no number (the annual report's p2). Only a column of
numerals is such a column: panels of words keep hx11's reading, panel by panel (test_overlay_panels_hx11)."""
from __future__ import annotations

from app.render.pages import Piece, overlay_order


def _p(x0, x1, base, text, size=11.0):
    return Piece(x0, x1, base, size, 0, "sans", 400, False, "sans", text)


def _contents() -> list[Piece]:
    ps = [_p(61, 200, 100, "Contents", size=28)]
    rows = [("ITC: Building a Future-Forward Enterprise", "i-xxiv"), ("Board of Directors and Committees", "01"),
            ("Your Directors", "02")]
    y = 140.0
    for label, num in rows:
        ps += [_p(61, 330, y, label), _p(490, 520, y, num)]
        y += 20
    # an entry on two lines, its number centred between them
    ps += [_p(61, 300, y, "Report on Corporate Governance"), _p(61, 320, y + 13, "(including Shareholder Information)"),
           _p(490, 505, y + 6.5, "12")]
    y += 33
    ps += [_p(61, 280, y, "CEO and CFO Compliance Certificate"), _p(490, 512, y, "129")]
    y += 20
    ps += [_p(61, 260, y, "Financial Highlights"), _p(61, 300, y + 20, "Awards & Accolades")]     # no numbers
    return ps


def test_contents_numbers_read_with_their_entries():
    order = [q.text for q in overlay_order(_contents())]
    assert order.index("i-xxiv") == order.index("ITC: Building a Future-Forward Enterprise") + 1
    assert order.index("01") == order.index("Board of Directors and Committees") + 1
    assert order.index("12") < order.index("CEO and CFO Compliance Certificate")
    assert order.index("129") == order.index("CEO and CFO Compliance Certificate") + 1
