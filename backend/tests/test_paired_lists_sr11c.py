"""Round 11 (sr11c): lists of names each with its number set side by side (a contents page's two
columns, "Chairman's Message … 2" | "Product Stewardship … 150"), app/extraction/layout.py
_paired_lists: each column's run of entries is a table of its own (name | number), never one table
read across both columns. Pure-function tests on word boxes: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word

SIZE = 7.0


def _piece(x0, y, text, size=SIZE, right=None):
    """Words of `text` from x0 (or ending at `right`, set flush right) on the line at y."""
    widths = [4 * len(t) for t in text.split()]
    x = x0 if right is None else right - (sum(widths) + 3 * (len(widths) - 1))
    out = []
    for t, w in zip(text.split(), widths):
        out.append(Word(t, (x, y, x + w, y + size + 1), size=size))
        x += w + 3
    return out


def _rows(words):
    lines = layout.group_lines(words)
    return [layout.Row(layout.split_segments(ln, 14.0)) for ln in lines]


def _two_columns():
    left = [("Chairman's Message", "2"), ("About this Report", "6"), ("About ITC", "8"), ("Value Creation Model", "20")]
    right = [("Sustainable Supply Chain and", "137"), ("Product Stewardship", "150"), ("Nutrition", "168"),
             ("Human Rights", "197")]
    words = []
    for k, ((ln, lp), (rn, rp)) in enumerate(zip(left, right)):
        y = 150 + 17 * k
        words += _piece(311, y, ln) + _piece(0, y, lp, right=540) + _piece(647, y, rn) + _piece(0, y, rp, right=876)
    # the first right entry's name runs on to a second line, set right under it
    words += _piece(647, 158, "Responsible Sourcing")
    return words


def test_two_lists_side_by_side_are_two_tables():
    rows = _rows(_two_columns())
    found = layout._paired_lists(rows, 8.0)
    assert len(found) == 2
    tables = sorted((t for t, _w in found), key=lambda t: t.bbox[0])
    assert [" ".join(w.text for w in lab) for lab, _c in tables[0].rows] == \
        ["Chairman's Message", "About this Report", "About ITC", "Value Creation Model"]
    assert [c[0][0].text for _l, c in tables[0].rows] == ["2", "6", "8", "20"]
    # the wrapped name is one name, its number on its first line
    assert " ".join(w.text for w in tables[1].rows[0][0]) == "Sustainable Supply Chain and Responsible Sourcing"
    assert [c[0][0].text for _l, c in tables[1].rows] == ["137", "150", "168", "197"]
    assert all(not layout.table_problems(t) for t in tables)


def test_a_heading_over_a_column_ends_its_run_and_stays_text():
    words = _two_columns()
    # a group's title and page range in the left column, then three more entries under it
    words += _piece(311, 230, "Approach to Sustainability", size=12) + _piece(311, 212, "22-61", size=12)
    for k, (n, pg) in enumerate([("Stakeholder Engagement", "23"), ("Material Issues", "30"), ("Governance", "50")]):
        y = 250 + 17 * k
        words += _piece(311, y, n) + _piece(0, y, pg, right=540) + _piece(647, y, f"Annexure {k}") + \
            _piece(0, y, str(269 + k), right=876)
    rows = _rows(words)
    found = layout._paired_lists(rows, 8.0)
    taken = {id(sg) for _t, where in found for _k, sg in where}
    left_tables = [t for t, _w in found if t.bbox[0] < 400]
    assert len(left_tables) == 2
    assert [len(t.rows) for t in sorted(left_tables, key=lambda t: t.bbox[1])] == [4, 3]
    # the title and the range over it are no entry of either table
    for r in rows:
        for sg in r.segments:
            if sg.text in ("Approach to Sustainability", "22-61"):
                assert id(sg) not in taken


def test_one_list_alone_and_a_statement_are_left_to_the_table_finder():
    # a single contents column: no other list beside it
    words = []
    for k, (n, pg) in enumerate([("Climate Change", "70"), ("Water Stewardship", "108"), ("Biodiversity", "98")]):
        words += _piece(311, 150 + 17 * k, n) + _piece(0, 150 + 17 * k, pg, right=540)
    assert layout._paired_lists(_rows(words), 8.0) == []
    # a statement: a name and two years' values on each line (a value never followed by a name)
    words = []
    for k, (n, a, b) in enumerate([("Revenue", "1,234", "1,100"), ("Other income", "56", "41"), ("Expenses", "900", "850")]):
        y = 150 + 17 * k
        words += _piece(40, y, n) + _piece(0, y, a, right=300) + _piece(0, y, b, right=380)
    assert layout._paired_lists(_rows(words), 8.0) == []


def test_lists_sharing_a_single_line_are_not_side_by_side():
    # two lists one above the other, sharing one line by chance: left alone
    words = []
    for k, (n, pg) in enumerate([("Alpha Report", "2"), ("Beta Report", "6"), ("Gamma Report", "8")]):
        words += _piece(311, 150 + 17 * k, n) + _piece(0, 150 + 17 * k, pg, right=540)
    for k, (n, pg) in enumerate([("Delta Annex", "70"), ("Epsilon Annex", "72"), ("Zeta Annex", "79")]):
        words += _piece(647, 184 + 17 * k, n) + _piece(0, 184 + 17 * k, pg, right=876)
    assert layout._paired_lists(_rows(words), 8.0) == []
