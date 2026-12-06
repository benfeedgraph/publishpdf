"""Round 11 (sr11c): words laid over a cut-out that holds a row of tiles, each a figure over its label
(the sustainability report's board composition under its donut: "04 / Executive Directors /
including Chairman & / Managing Director", "09 / Non-Executive / Independent / Directors",
"04 / Non-Executive / Non-Independent / Directors"), are read tile by tile, never a line of one tile
then the line of the next (app/render/pages.py overlay_order, _figure_tiles). Pure-function tests on
positioned words."""

from __future__ import annotations

from app.render.pages import Piece, _overlay_order, overlay_order


def _p(x, y, text, size=7.5):
    return Piece(x, x + 4 * len(text), y, size, 0, "arimo", 400, False, "sans", text)


def _board():
    ps = [_p(396, 290, "Composition of the Board"), _p(398, 305, "23.53%"), _p(520, 305, "23.53%"), _p(520, 335, "52.94%")]
    for x, lines in ((398, ["04", "Executive Directors", "including Chairman &", "Managing Director"]),
                     (498, ["09", "Non-Executive", "Independent", "Directors"]),
                     (598, ["04", "Non-Executive", "Non-Independent", "Directors"])):
        for k, t in enumerate(lines):
            ps.append(_p(x, 376 + 9 * k, t, size=10 if k == 0 else 6))
    return ps


def test_tiles_side_by_side_are_read_tile_by_tile():
    got = [q.text for q in overlay_order(_board())]
    assert got == ["Composition of the Board", "23.53%", "23.53%", "52.94%",
                   "04", "Executive Directors", "including Chairman &", "Managing Director",
                   "09", "Non-Executive", "Independent", "Directors",
                   "04", "Non-Executive", "Non-Independent", "Directors"]
    assert [q.text for q in _overlay_order(_board())][4:7] == ["04", "09", "04"]     # (row by row before)


def test_a_table_or_a_chart_keeps_its_order():
    # a table: a column of row names (no figure on top) beside columns of values
    ps = [_p(400, 300, "Revenue"), _p(400, 312, "EBITDA"), _p(400, 324, "PAT"),
          _p(470, 300, "1,234"), _p(470, 312, "456"), _p(470, 324, "210"),
          _p(520, 300, "1,100"), _p(520, 312, "400"), _p(520, 324, "190")]
    assert overlay_order(ps) == _overlay_order(ps)
    # a bar chart's values over its category names, one row each: as before (value then name)
    ps = [_p(400, 280, "3642"), _p(460, 260, "4482"), _p(520, 240, "5021"),
          _p(400, 300, "FY10"), _p(460, 300, "FY11"), _p(520, 300, "FY12")]
    assert [q.text for q in overlay_order(ps)] == [q.text for q in _overlay_order(ps)]
