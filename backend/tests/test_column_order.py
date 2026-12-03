"""Text set in columns is read column by column (app/extraction/layout.py column_gutters,
_column_order):

  - two or three columns of running text: each column top to bottom before the next, even
    when the columns' paragraphs break at the same height, and even when the gutter is narrower
    than the gap that splits a line into pieces (the lines are cut at the gutter);
  - a full-width title over the columns stays first, a full-width note under them stays last;
  - a line that runs across the gutter is no column break: the text above and below it are
    separate column sets, read in turn;
  - a list of labels and figures (a name, then a value) keeps its row-by-row order.

Pure-function tests on word boxes: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word

SIZE = 9.0
LINE = 12.0      # line pitch
WORD = 30.0      # one word's width
SPACE = 3.0      # a word space


def _line(x0, y, n, tag):
    """One line of n words at (x0, y), each word tagged so its column and line can be told."""
    out = []
    x = x0
    for k in range(n):
        out.append(Word(f"{tag}w{k}", (x, y, x + WORD, y + 10), size=SIZE))
        x += WORD + SPACE
    return out


def _column(x0, y0, lines, n, tag, gap_after=()):
    words, y = [], y0
    for i in range(lines):
        words += _line(x0, y, n, f"{tag}{i}")
        y += LINE + (LINE if i in gap_after else 0)
    return words


def _page(words, w=600, h=800):
    return PageData(1, w, h, "text_layer", words, "usable text layer")


def _order(words):
    els = layout.analyse_page(_page(words), set(), SIZE)
    return [layout._text(e) for e in els if isinstance(e, layout.TextEl)]


def _first_tag(text):
    return text.split("w", 1)[0]


# column x positions: 4 words a line (129 wide), gutters of 15 (narrower than the 22 pt gap
# that splits a line's pieces, so the lines run across the gutter until cut at it)
COLS = (40, 184, 328)


def test_two_columns_are_read_one_after_the_other():
    left = _column(COLS[0], 100, 8, 4, "L", gap_after=(3,))
    right = _column(COLS[1], 100, 8, 4, "R", gap_after=(3,))
    texts = _order(left + right)
    tags = [_first_tag(t) for t in texts]
    # the left column's two paragraphs, then the right column's: never interleaved
    assert tags == ["L0", "L4", "R0", "R4"], texts
    # no paragraph holds words of both columns
    assert all(len({w[0] for w in t.split()}) == 1 for t in texts), texts
    assert all(len(t.split()) == 16 for t in texts)


def test_three_columns_left_to_right():
    words = [w for k, x in enumerate(COLS) for w in _column(x, 100, 6, 4, "ABC"[k])]
    assert [_first_tag(t) for t in _order(words)] == ["A0", "B0", "C0"]


def test_full_width_title_stays_above_and_note_below():
    title = [Word("Title", (40, 50, 120, 70), size=18.0), Word("over", (126, 50, 200, 70), size=18.0),
             Word("columns", (206, 50, 420, 70), size=18.0)]
    left = _column(COLS[0], 100, 6, 4, "L")
    right = _column(COLS[1], 100, 6, 4, "R")
    note = _line(40, 200, 9, "N0")      # one line across both columns, under them
    texts = _order(title + left + right + note)
    assert texts[0].startswith("Title")
    assert [_first_tag(t) for t in texts[1:]] == ["L0", "R0", "N0"], texts


def test_a_line_across_the_gutter_is_no_column_break():
    top_left = _column(COLS[0], 100, 6, 4, "A")
    top_right = _column(COLS[1], 100, 6, 4, "B")
    across = _line(40, 184, 9, "X0")    # a full-width line between the two column sets
    low_left = _column(COLS[0], 208, 6, 4, "C")
    low_right = _column(COLS[1], 208, 6, 4, "D")
    texts = _order(top_left + top_right + across + low_left + low_right)
    tags = [_first_tag(t) for t in texts]
    assert tags.index("A0") < tags.index("B0") < tags.index("X0") < tags.index("C0") < tags.index("D0"), texts
    gutters = layout.column_gutters(top_left + top_right + across + low_left + low_right)
    # the crossing line ends the gutter: one gutter above it, one below, none through it
    assert gutters and all(g[3] <= 185 or g[1] >= 194 for g in gutters), gutters


def test_label_and_value_rows_keep_row_order():
    # "Name  12.5" rows: a short label and one figure each, side by side: not running text
    words = []
    for i in range(6):
        y = 100 + i * LINE
        words += [Word(f"Name{i}", (40, y, 90, y + 10), size=SIZE), Word(f"{10 + i}.5", (200, y, 230, y + 10), size=SIZE)]
    assert layout.column_gutters(words) == []


def test_right_to_left_script_reads_right_column_first():
    def rtl(words):
        return [Word("א" * 3 + w.text, w.bbox, size=SIZE) for w in words]
    left = rtl(_column(COLS[0], 100, 6, 4, "L"))
    right = rtl(_column(COLS[1], 100, 6, 4, "R"))
    texts = _order(left + right)
    assert [t.split()[0].lstrip("א")[:2] for t in texts] == ["R0", "L0"], texts


def test_name_and_role_rows_are_no_columns():
    # "A. Kant | Independent Director" rows: two words a side, no running text on either side
    words = []
    for i in range(6):
        y = 100 + i * LINE
        words += [Word("A.", (40, y, 50, y + 10), size=SIZE), Word(f"Name{i}", (53, y, 90, y + 10), size=SIZE),
                  Word("Independent", (160, y, 210, y + 10), size=SIZE), Word("Director", (213, y, 250, y + 10), size=SIZE)]
    assert layout.column_gutters(words) == []


def test_narrow_columns_of_long_words_are_columns():
    # two words a line on the left (a narrow column), four on the right
    left = _column(40, 100, 6, 2, "L")
    right = _column(184, 100, 6, 4, "R")
    assert [_first_tag(t) for t in _order(left + right)] == ["L0", "R0"]


def test_short_labels_with_values_far_right_are_no_columns():
    # "Biscuits & Cakes        #1 in Cream Biscuits": labels end far short of the values
    words = []
    for i, n in enumerate((2, 3, 4, 2, 3, 2)):
        y = 100 + i * LINE
        words += _line(40, y, n, f"K{i}") + _line(300, y, 4, f"V{i}")
    assert layout.column_gutters(words) == []


def test_items_paired_line_by_line_are_read_across():
    # a name and its role on each row, every one a line of its own beside its partner: even when
    # a gutter runs between them, the rows are read across
    left, right = [], []
    for i in range(6):
        y = 100 + i * 2 * LINE
        left.append(layout.TextEl("paragraph", [_line(COLS[0], y, 4, f"L{i}")], SIZE))
        right.append(layout.TextEl("paragraph", [_line(COLS[1], y, 4, f"R{i}")], SIZE))
    gutter = (COLS[0] + 4 * (WORD + SPACE), 100, COLS[1], 100 + 12 * LINE)
    out = layout._column_order(left + right, [gutter], lambda e: (round(e.bbox[1] / 6), e.bbox[0]))
    assert [_first_tag(layout._text(e)) for e in out][:4] == ["L0", "R0", "L1", "R1"]
