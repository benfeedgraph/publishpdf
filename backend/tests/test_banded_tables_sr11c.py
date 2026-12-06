"""Round 11 (sr11c): a table drawn as a band of column names over its body, the two the same width
(the sustainability report's directors' table: "Director | Category | No. of other Directorship(s) |
Tenure … | No. of Membership(s) …" on a coloured band, the rows under it), app/extraction/layout.py
banded_tables: read by its columns, a row at each name, the lines under a name carrying its cells on.
Pure-function tests on word boxes: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word

SIZE = 9.0
BAND = (56, 182, 529, 283)
BODY = (56, 283, 529, 730)


def _piece(x0, y, text, bold=False, size=SIZE):
    out, x = [], x0
    for t in text.split():
        out.append(Word(t, (x, y, x + 4.5 * len(t), y + size + 1), size=size, bold=bold))
        x += 4.5 * len(t) + 2.5
    return out


def _directors():
    head = _piece(60, 228, "Director", True) + _piece(160, 228, "Category", True) + \
        _piece(295, 222, "No. of other", True) + _piece(289, 234, "Directorship(s)", True) + \
        _piece(380, 216, "Tenure on", True) + _piece(380, 228, "the Board", True) + _piece(380, 240, "(years)", True) + \
        _piece(440, 204, "No. of", True) + _piece(440, 216, "Memberships", True) + _piece(440, 228, "of Committees", True)
    rows = []
    for y, name, cat, a, b, c in ((290, "S. Puri", "Chairman & Managing Director", "7", "10", "Nil"),
                                  (310, "S. Dutta", "Executive Director &", "10", "4", "2"),
                                  (350, "H. Malik", "Executive Director", "1", "3", "Nil"),
                                  (370, "A. Kant", "Independent Director", "5", "…", "1")):
        rows += _piece(60, y, name) + _piece(160, y, cat) + _piece(323, y, a) + _piece(395, y, b) + _piece(475, y, c)
    rows += _piece(160, 322, "Chief Financial Officer") + _piece(445, 322, "(also as Chairperson)")
    return head, rows


def test_a_directors_table_on_a_band_is_read_by_its_columns():
    head, rows = _directors()
    found = layout.banded_tables(head + rows, [BAND, BODY])
    assert len(found) == 1
    t, ids = found[0]
    assert [w.text for w in t.corner_words] == ["Director"]
    assert [" ".join(w.text for w in c) for c in t.header_label_words] == \
        ["Category", "No. of other Directorship(s)", "Tenure on the Board (years)", "No. of Memberships of Committees"]
    txt = lambda ws: " ".join(w.text for w in ws or [])  # noqa: E731
    assert [txt(lab) for lab, _c in t.rows] == ["S. Puri", "S. Dutta", "H. Malik", "A. Kant"]
    assert [txt(c) for c in t.rows[1][1]] == ["Executive Director & Chief Financial Officer", "10", "4",
                                              "2 (also as Chairperson)"]
    assert [txt(c) for c in t.rows[0][1]] == ["Chairman & Managing Director", "7", "10", "Nil"]
    assert ids == {id(w) for w in head + rows}
    assert not layout.table_problems(t)


def test_a_table_of_figures_on_a_band_is_left_to_the_table_finder():
    head = _piece(300, 228, "FY2026", True) + _piece(400, 228, "FY2025", True)
    rows = []
    for k, (n, a, b) in enumerate((("Revenue", "1,234", "1,100"), ("EBITDA", "456", "400"), ("PAT", "210", "190"),
                                   ("EPS", "16.1", "15.2"))):
        rows += _piece(60, 290 + 16 * k, n) + _piece(300, 290 + 16 * k, a) + _piece(400, 290 + 16 * k, b)
    assert layout.banded_tables(head + rows, [BAND, BODY]) == []


def test_a_card_with_a_title_bar_is_no_table():
    head = _piece(60, 228, "Consultation Mechanism", True)
    body = _piece(60, 290, "Partnerships for implementation of programmes") + _piece(60, 302, "Discussions on community issues")
    assert layout.banded_tables(head + body, [BAND, BODY]) == []
    # nor a band over a box of another width (two panels, one over the other)
    head, rows = _directors()
    assert layout.banded_tables(head + rows, [BAND, (56, 283, 400, 730)]) == []
