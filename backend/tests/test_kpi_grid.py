"""A KPI grid (Standalone: "Gross Revenue ▲ 28%" | "Net Revenue ▼ 14%" / "EBITDA ▼ 28%" | "PAT ▼ 27%"):

  - a line drawn down between the grid's cells, with no word across it, parts the names on either
    side: "Gross Revenue" and "Net Revenue" are two names, never one "Gross Revenue Net Revenue";
  - a direction triangle in a run of its own before a value says which way the value moved: the
    paragraph "▲ 28%" is that value with its arrow, never a list item whose arrow the page drops.
"""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word
from app.render import story

S = 22.0


def line(text, x, y, *, size=S, bold=False) -> list[Word]:
    out, cx = [], x
    for t in text.split():
        w = 0.45 * size * len(t)
        out.append(Word(t, (cx, y, cx + w, y + size), 1.0, size, bold))
        cx += w + 0.25 * size
    return out


def test_a_line_drawn_between_two_cells_parts_their_names():
    ws = line("Gross Revenue", 84, 163, bold=True) + line("Net Revenue", 250, 163, bold=True)
    ws += line("28%", 133, 202, size=18.8) + line("14%", 290, 202, size=18.8)
    ws += line("EBITDA", 115, 295, bold=True) + line("PAT", 292, 295, bold=True)
    ws += line("28%", 133, 333, size=18.8) + line("27%", 290, 333, size=18.8)
    page = PageData(1, 960, 540, "text_layer", ws, "test", dividers=[(234, 157, 234, 383)])
    texts = [" ".join(w.text for ln in e.lines for w in ln) for e in layout.analyse_page(page, set(), 18.8)
             if isinstance(e, layout.TextEl)]
    assert "Gross Revenue" in texts and "Net Revenue" in texts
    assert not any("Gross Revenue Net Revenue" in t for t in texts)


def test_a_direction_triangle_before_a_value_is_no_bullet():
    up = {"type": "paragraph", "runs": [{"t": "▲", "c": "#00b050"}, {"t": " 28%"}]}
    assert story.bullet_runs(up) is None
    item = {"type": "paragraph", "runs": [{"t": "▪"}, {"t": " Revenue up 16%"}]}
    assert story.bullet_runs(item) == [{"t": " Revenue up 16%"}]


def test_a_centred_label_over_two_lines_is_one_paragraph():
    """"Business Transfer" / "Agreement", centred in a row's label cell: the second line starts
    further right, centred under the first — one label, never "Agreement" as a heading of its own."""
    ws = line("Business Transfer", 71, 159, size=18) + line("Agreement", 101.5, 180, size=18)
    ws += line("Acquisition of the Pulp and Paper Undertaking as a going concern", 237, 100, size=16)
    ws += line("on a slump sale basis subject to closing adjustments", 237, 122, size=16)
    page = PageData(1, 960, 540, "text_layer", ws, "test")
    texts = [" / ".join(" ".join(w.text for w in ln) for ln in e.lines) for e in layout.analyse_page(page, set(), 16.0)
             if isinstance(e, layout.TextEl)]
    assert "Business Transfer / Agreement" in texts


def _grid_page(rules, images=()):
    ws = line("Gross Revenue", 84, 163, bold=True) + line("Net Revenue", 250, 163, bold=True)
    ws += line("▲ 28%", 110, 202, size=18.8) + line("▼ 14%", 266, 202, size=18.8)
    ws += line("EBITDA", 115, 295, bold=True) + line("PAT", 292, 295, bold=True)
    ws += line("▼ 28%", 110, 333, size=18.8) + line("▼ 27%", 266, 333, size=18.8)
    return PageData(1, 960, 540, "text_layer", ws, "test", dividers=[(234, 157, 234, 383)], rules=list(rules),
                    image_regions=list(images))


def _texts(page):
    return [" ".join(w.text for ln in e.lines for w in ln) for e in layout.analyse_page(page, set(), 18.8)
            if isinstance(e, layout.TextEl)]


def test_a_grid_of_cells_parted_by_crossing_lines_reads_row_by_row():
    """One line down between the columns, one across between the rows: the cells are read row by
    row — Gross Revenue, its value, Net Revenue, its value, then EBITDA and PAT — never each column
    down both rows."""
    assert _texts(_grid_page([(73, 269, 384)])) == ["Gross Revenue", "▲ 28%", "Net Revenue", "▼ 14%",
                                                      "EBITDA", "▼ 28%", "PAT", "▼ 27%"]


def test_a_line_that_only_meets_the_column_line_or_crosses_it_on_a_picture_cuts_no_rows():
    """A line across that stops at the line down (a "T") is no grid; nor are lines crossing on a
    picture (the picture's own lines): the columns read down as before."""
    column_first = ["Gross Revenue", "▲ 28%", "EBITDA", "▼ 28%", "Net Revenue", "▼ 14%", "PAT", "▼ 27%"]
    assert _texts(_grid_page([(73, 269, 234)])) == column_first
    assert layout.grid_dividers(_grid_page([(73, 269, 384)], images=[(200, 250, 270, 290)])) == [(234, 157, 234, 383)]
    assert layout.grid_dividers(_grid_page([(73, 269, 384)])) == [(234, 157, 234, 269), (234, 269, 234, 383)]
