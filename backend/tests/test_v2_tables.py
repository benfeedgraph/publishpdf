"""v2: a labelled table's columns set from where its pieces are printed (app/v2/tables.py).

  - the column bands are the stretches the rows print in, cut where a gap stays empty all the way
    down (rows with two or more filled cells only: a section label or a group header across a gap
    doesn't close it);
  - a cell holding lines of two bands is split, every row gets one cell per band, the model's rows
    and the lines' order in a cell stay;
  - a header line over several bands is recorded as a span; the counts before and after are given.
"""

from __future__ import annotations

from app.v2 import tables


def _t(i: str, x0: float, x1: float, y: float, text: str = "x") -> dict:
    return {"id": i, "text": text, "bbox": [x0, y, x1, y + 9], "size": 8.0, "bold": False, "italic": False,
            "colour": "#000000", "font": "F"}


def _page() -> dict:
    # columns: label 40-200 | number 300-360 | amount 380-420 | prior number 480-540 | prior amount 560-600
    text = [
        _t("h1", 300, 420, 10, "As at 2026"), _t("h2", 480, 600, 10, "As at 2025"),            # group headers
        _t("h3", 300, 360, 22), _t("h4", 380, 420, 22), _t("h5", 480, 540, 22), _t("h6", 560, 600, 22),
        _t("s1", 40, 470, 40, "A section label set right across the table"),                 # a lone label row
        _t("a1", 40, 200, 55), _t("a2", 330, 360, 55), _t("a3", 390, 420, 55), _t("a4", 520, 540, 55), _t("a5", 590, 600, 55),
        _t("b1", 40, 180, 70), _t("b2", 310, 360, 70), _t("b3", 395, 420, 70), _t("b4", 530, 540, 70), _t("b5", 585, 600, 70),
    ]
    return {"page": 1, "width": 640, "height": 200, "text": text, "images": [], "drawings": []}


def test_a_cell_holding_two_columns_is_split_and_every_row_gets_every_column():
    block = {"type": "table", "title_ids": [], "ids": ["p1-d1"],
             "header_rows": [[[], ["h1"], ["h2"]], [[], ["h3", "h4"], ["h5", "h6"]]],
             "rows": [[["s1"]],
                      [["a1"], ["a2", "a3"], ["a4", "a5"]],          # a year's two columns in one cell each
                      [["b1"], ["b2"], ["b3"], ["b4", "b5"]]]}
    got = tables.columns(block, _page())
    assert got == {"bands": 5, "cells_over_bands_before": 5, "cells_over_bands_after": 0, "rows_split": 0}
    assert block["rows"] == [[["s1"], [], [], [], []],
                             [["a1"], ["a2"], ["a3"], ["a4"], ["a5"]],
                             [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]]]
    assert block["header_rows"] == [[[], ["h1"], [], ["h2"], []], [[], ["h3"], ["h4"], ["h5"], ["h6"]]]
    assert block["header_spans"] == [[0, 1, 2], [0, 3, 2]]
    assert block["ids"] == ["p1-d1"]


def test_a_table_whose_columns_are_already_right_is_left_as_it_is():
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [],
             "rows": [[["a1"], ["a2"], ["a3"], ["a4"], ["a5"]], [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]]]}
    rows = [list(map(list, r)) for r in block["rows"]]
    assert tables.columns(block, _page())["cells_over_bands_before"] == 0
    assert block["rows"] == rows and "header_spans" not in block


def test_a_table_of_one_column_is_not_touched():
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [], "rows": [[["s1"]], [["a1"]]]}
    assert tables.columns(block, _page()) == {"bands": 0, "cells_over_bands_before": 0, "cells_over_bands_after": 0}
    assert block["rows"] == [[["s1"]], [["a1"]]]


def test_a_sub_heading_stacked_over_an_items_line_is_a_row_of_its_own():
    page = _page()
    blue = {"bold": True, "colour": "#1f4e9a"}
    page["text"] += [dict(_t("q1", 40, 120, 85, "Quoted"), **blue),
                     dict(_t("q2", 50, 190, 97, "Government Stock"), **blue),
                     _t("c1", 50, 200, 109, "6.01% - 2030"), _t("c2", 330, 360, 109), _t("c3", 395, 420, 109),
                     _t("w1", 40, 200, 124, "A label wrapped"), _t("w2", 40, 160, 136, "onto a second line"),
                     _t("w3", 330, 360, 136), _t("w4", 395, 420, 136)]
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [],
             "rows": [[["a1"], ["a2"], ["a3"], ["a4"], ["a5"]],
                      [["q1", "q2", "c1"], ["c2"], ["c3"], [], []],        # sub-headings and an item in one row
                      [["w1", "w2"], ["w3"], ["w4"], [], []]]}              # a wrapped label: one row
    got = tables.columns(block, page)
    assert got["rows_split"] == 1
    assert block["rows"][1:] == [[["q1", "q2"], [], [], [], []],
                                 [["c1"], ["c2"], ["c3"], [], []],
                                 [["w1", "w2"], ["w3"], ["w4"], [], []]]
