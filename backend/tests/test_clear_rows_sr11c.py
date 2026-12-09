"""Round 11 (sr11c): a line of values standing wholly clear of a table's rows across the page, and set
in another drawn box than theirs, is no row of that table (app/extraction/layout.py _find_tables): a
contents column's lone page range ("22-61", under its group's title) and a photo tile's label on its
bar with its range far to the right ("Creating Sustained Economic Value 62-67") are never read as one
table (which failed the checks and was kept as a picture, the tile's label with it). A chart's labels
stepping across the page on no box of their own stay one (test_chart_tables' staircase).
Pure-function tests on word boxes."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word

SIZE = 9.0


def _piece(x0, y, text, size=SIZE):
    out, x = [], x0
    for t in text.split():
        out.append(Word(t, (x, y, x + 5 * len(t), y + size + 1), size=size))
        x += 5 * len(t) + 3
    return out


def _rows(words):
    return [layout.Row(layout.split_segments(ln, 14.0)) for ln in layout.group_lines(words)]


def test_a_range_and_a_far_off_tiles_figure_are_no_table():
    words = _piece(915, 262, "Creating Sustained") + _piece(1100, 268, "62-67", size=14) + \
        _piece(915, 274, "Economic Value") + _piece(311, 292, "22-61", size=14)
    bar = (904, 258, 1152, 300)                       # the tile's label bar under its photo
    assert layout._find_tables(_rows(words), 10.0, None, ([], [bar])) == []
    # (with no box round either, they stay as before: one run of lone values)
    assert len(layout._find_tables(_rows(words), 10.0)) == 1


def test_a_tables_rows_still_read_whole():
    words = []
    for k, (n, a, b) in enumerate([("Revenue", "1,234", "1,100"), ("Other income", "56", "41"),
                                   ("Expenses", "900", "850"), ("Profit", "390", "291")]):
        y = 150 + 14 * k
        words += _piece(40, y, n) + _piece(260, y, a) + _piece(340, y, b)
    found = layout._find_tables(_rows(words), 10.0)
    assert len(found) == 1 and len(found[0][0].rows) == 4
    # a total set at the far right under the last value column still shares its column's extent
    words += _piece(340, 150 + 14 * 4, "1,991")
    found = layout._find_tables(_rows(words), 10.0)
    assert len(found) == 1 and len(found[0][1]) == 5


def test_a_second_table_beside_and_under_the_first_is_its_own():
    words = []
    for k, (n, a) in enumerate([("Alpha", "12"), ("Beta", "15"), ("Gamma", "18")]):
        words += _piece(40, 150 + 14 * k, n) + _piece(200, 150 + 14 * k, a)
    for k, (n, a) in enumerate([("Delta", "21"), ("Epsilon", "24"), ("Zeta", "27")]):
        words += _piece(600, 192 + 14 * k, n) + _piece(760, 192 + 14 * k, a)
    frames = ([], [(30, 140, 240, 192), (590, 186, 800, 234)])     # each table on its own panel
    found = layout._find_tables(_rows(words), 10.0, None, frames)
    assert sorted(len(t.rows) for t, _ix in found) == [3, 3]
