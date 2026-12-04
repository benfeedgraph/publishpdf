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
