"""Round 11 (sr11b): a drawn chart's region on a spread (app/extraction/layout.py): a region running
across the fold, its part on the other page holding a passage of that page's running text (lines of
several words one under another), is cut at the fold to the page holding more of it; labels or tiles
of a few words a line across the fold leave it whole.
Pure-function tests on word boxes: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import Word

SIZE = 9.0


def _line(x0, y, text):
    out, x = [], x0
    for t in text.split():
        out.append(Word(t, (x, y, x + 5 * len(t), y + 10), size=SIZE))
        x += 5 * len(t) + 3
    return out


def test_a_region_across_a_spread_s_fold_is_cut_to_its_page():
    fold = (594, 0, 596, 842)
    region = (30, 0, 903, 821)
    prose = [w for k in range(6) for w in _line(650, 150 + 12 * k, "Public perception of a business and its brand is influenced")]
    assert layout._cut_at_fold(region, fold, prose) == (30, 0, 595.0, 821)
    # labels only across the fold (a chart drawn over both pages): left whole
    labels = _line(650, 150, "FY24") + _line(700, 150, "FY25")
    assert layout._cut_at_fold(region, fold, labels) == region
    # tiles of a few words a line (a figure's label over two or three lines): left whole
    tiles = [w for k, t in enumerate(["Households Covered", "through ITC's Solid", "Waste Management"]) for w in _line(920, 150 + 12 * k, t)]
    assert layout._cut_at_fold(region, fold, tiles) == region
    # a region on one page only: untouched
    assert layout._cut_at_fold((30, 0, 500, 821), fold, prose) == (30, 0, 500, 821)


def test_a_passage_set_in_a_drawn_box_across_the_fold_leaves_the_region_whole():
    # a diagram across the spread whose passages sit in its own boxes (an "Enablers" band of
    # boxes running over both pages): not the other page's own text
    fold = (594, 0, 596, 842)
    region = (30, 0, 903, 821)
    boxed = [w for k in range(6) for w in _line(650, 150 + 12 * k, "For superior performance the Company's governance processes ensure")]
    assert layout._cut_at_fold(region, fold, boxed, [(640, 140, 800, 240)]) == region
    assert layout._cut_at_fold(region, fold, boxed) == (30, 0, 595.0, 821)
