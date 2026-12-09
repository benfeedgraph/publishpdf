"""A card's pieces as the sustainability report's ambition cards set them (app/render/elements.py,
app/render/web_layout.py):

  - a line set up to the right of another line of its block, a gap apart ("ITC*" beside and above
    "2018-19") is no wrap of it: two texts;
  - an ambition card's narrow left column (status, the bar's year, the baseline) beside a column
    of texts flush at one left edge reads column by column, never dealt in between the column's
    labels and values; a box of figures (a table's columns) still reads row by row.

Pure-function tests: no PDF, no database."""

from __future__ import annotations

from app.render.elements import Element, _side_by_side
from app.render.web_layout import _flush_columns


def _line(x0, y0, x1, y1, text, size):
    return {"bbox": (x0, y0, x1, y1), "spans": [{"size": size, "text": text, "flags": 0, "font": "Helv", "color": 0}]}


def _block(lines):
    return {"type": 0, "lines": lines,
            "bbox": (min(l["bbox"][0] for l in lines), min(l["bbox"][1] for l in lines),
                     max(l["bbox"][2] for l in lines), max(l["bbox"][3] for l in lines))}


def _t(id, box, text="word word", size=8.0) -> Element:
    return Element(id, "text", box, text=text, html=text, size=size, bold=False, color="#111111",
                   safe=True, lines=1, meta={})


def test_a_line_up_to_the_right_of_another_is_not_its_wrap():
    blk = _block([_line(227, 441, 258, 450, "2018-19", 7.5), _line(273, 432, 287, 440, "ITC*", 7.0)])
    assert sorted(" ".join(sp["text"] for ln in b["lines"] for sp in ln["spans"]) for b in _side_by_side(blk)) == \
        ["2018-19", "ITC*"]
    # a line set down to the right of the one before (a staggered title) stays as it was: one block
    staggered = _block([_line(100, 100, 150, 112, "Making", 10), _line(165, 113, 215, 125, "Waves", 10)])
    assert len(_side_by_side(staggered)) == 1


# the "50% reduction in Specific GHG Emissions" ambition card, its title bar left out
GHG = [_t("ach", (223, 337, 258, 347), "Achieved"), _t("tgt", (273, 349, 295, 357), "Target"),
       _t("v50", (273, 356, 304, 373), "50%", 11), _t("txt", (273, 374, 346, 401), "reduction in Specific GHG Emissions"),
       _t("perf", (274, 407, 358, 415), "Performance FY 2025-26"), _t("v53", (273, 416, 296, 429), "53%", 11),
       _t("yr", (231, 414, 252, 423), "2030"), _t("base", (219, 432, 268, 450), "Baseline Year: 2018-19"),
       _t("itc", (273, 432, 287, 440), "ITC*"), _t("v31", (273, 446, 292, 459), "31%", 11),
       _t("pb", (273, 460, 330, 484), "Paperboards & Specialty Papers Business")]


def test_an_ambition_cards_narrow_column_reads_before_its_flush_column():
    parts = _flush_columns(GHG)
    assert [[e.id for e in p] for p in parts] == [["ach"], ["yr", "base"],
                                                  ["tgt", "v50", "txt", "perf", "v53", "itc", "v31", "pb"]]


def test_labels_level_with_their_values_and_boxes_of_figures_are_not_split():
    rows = [_t("l1", (40, 100, 120, 110), "Revenue"), _t("v1", (140, 100, 180, 110), "₹500 cr"),
            _t("l2", (40, 115, 120, 125), "EBITDA"), _t("v2", (140, 115, 180, 125), "₹200 cr"),
            _t("l3", (40, 130, 120, 140), "PAT"), _t("v3", (140, 130, 180, 140), "₹150 cr")]
    assert _flush_columns(rows) is None
    figures = [_t("a", (40, 100, 80, 110), "3,232"), _t("b", (40, 130, 80, 140), "10,20,000"),
               _t("c", (90, 100, 120, 110), "29.33"), _t("d", (90, 115, 120, 125), "9.47"),
               _t("e", (90, 130, 120, 140), "0.01"), _t("f", (90, 145, 120, 155), "70.07")]
    assert _flush_columns(figures) is None
