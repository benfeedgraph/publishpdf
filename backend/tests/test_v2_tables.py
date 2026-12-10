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


def test_items_stacked_in_one_row_each_with_its_own_figures_are_rows_of_their_own():
    # a statement row whose sub-items (each a label with its own figures, one under another) the
    # model put in one row; a sub-item's label wraps onto a line of its own under its figures
    page = _page()
    page["text"] += [_t("o1", 40, 200, 85, "OTHER COMPREHENSIVE INCOME"), _t("o2", 330, 360, 85, "(178.27)"),
                     _t("o3", 395, 420, 85, "443.11"),
                     _t("i1", 40, 190, 97, "A (i) Items not reclassified"), _t("i2", 330, 360, 97, "(179.03)"),
                     _t("i3", 395, 420, 97, "463.54"),
                     _t("j1", 40, 200, 110, "(ii) Income tax relating to items"), _t("j2", 330, 360, 111, "23.44"),
                     _t("j3", 395, 420, 111, "(64.34)"), _t("j4", 50, 120, 117, "to profit or loss"),
                     _t("w1", 40, 200, 140, "A label wrapped"), _t("w2", 330, 360, 146, "12.5"), _t("w3", 395, 420, 146, "7"),
                     _t("w4", 40, 160, 152, "onto a second line")]
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [],
             "rows": [[["a1"], ["a2"], ["a3"], ["a4"], ["a5"]],
                      [["o1", "i1", "j1", "j4"], ["o2", "i2", "j2"], ["o3", "i3", "j3"], [], []],
                      [["w1", "w4"], ["w2"], ["w3"], [], []]]}               # (figures between its two lines: one row)
    got = tables.columns(block, page)
    assert got["rows_split"] == 2
    assert block["rows"][1:] == [[["o1"], ["o2"], ["o3"], [], []],
                                 [["i1"], ["i2"], ["i3"], [], []],
                                 [["j1", "j4"], ["j2"], ["j3"], [], []],
                                 [["w1", "w4"], ["w2"], ["w3"], [], []]]


def test_rows_cut_out_of_one_label_tile_are_one_row_and_the_tile_is_its_backdrop():
    # a panel of rows, each label printed on a dark tile (a picture) with an icon beside it, and a
    # description wrapped over lines; the model cut the first tile's height into 3 rows
    text = [_t("l1", 602, 630, 134, "Retail"), _t("l2", 605, 627, 152, "Tech"),
            _t("d1", 660, 872, 121, "• App for online ordering with"), _t("d2", 669, 722, 134, "top outlets"),
            _t("d3", 660, 822, 149, "• Virtual Salesman App"), _t("d4", 669, 831, 162, "ordering"),
            _t("l3", 606, 626, 205, "POS"), _t("d5", 665, 878, 205, "AI driven offers")]
    pic = lambda i, b: {"id": i, "bbox": b, "xref": 1, "pixels": [9, 9]}  # noqa: E731
    page = {"page": 19, "width": 960, "height": 540, "text": text, "drawings": [],
            "images": [pic("t1", [579, 118, 652, 184]), pic("c1", [551, 126, 575, 163]),
                       pic("t2", [579, 181, 652, 246]), pic("c2", [549, 200, 573, 226])]}
    block = {"type": "table", "title_ids": [], "ids": ["frame"], "header_rows": [],
             "rows": [[["t1", "c1"], ["d1"]], [["l1", "l2"], ["d2", "d3"]], [[], ["d4"]],
                      [["t2", "c2", "l3"], ["d5"]]]}
    got = tables.columns(block, page)
    assert got["rows_by_tiles"] == 2
    assert block["rows"] == [[["c1", "l1", "l2"], ["d1", "d2", "d3", "d4"]], [["c2", "l3"], ["d5"]]]
    assert block["ids"] == ["frame", "t1", "t2"]


def test_a_header_row_holding_a_years_line_and_its_sub_columns_names_is_two_header_rows():
    page = _page()
    block = {"type": "table", "title_ids": [], "ids": [],
             "header_rows": [[[], ["h1", "h3"], ["h4"], ["h2", "h5"], ["h6"]]],
             "rows": [[["a1"], ["a2"], ["a3"], ["a4"], ["a5"]], [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]]]}
    got = tables.columns(block, page)
    assert got["header_tiers_split"] == 1
    assert block["header_rows"] == [[[], ["h1"], [], ["h2"], []], [[], ["h3"], ["h4"], ["h5"], ["h6"]]]


def test_a_years_items_and_subtotals_in_staggered_columns_under_one_header_are_one_column():
    text = [_t("y1", 340, 430, 10, "For the year 2026"), _t("y2", 460, 540, 10, "For the year 2025")]
    rows = []
    for n, (a, sub) in enumerate([(1, 0), (1, 0), (1, 0), (0, 1), (1, 0), (0, 1)]):
        y = 30 + 12 * n
        text += [_t(f"l{n}", 40, 200, y, f"item {n}")]
        cells = [[f"l{n}"]]
        text += [_t(f"c{n}", 345 if a else 395, 383 if a else 434, y, "12.5")]       # 2026: items and subtotals bridged
        cells.append([f"c{n}"])
        text += [_t(f"p{n}", 444 if a else 495, 488 if a else 539, y, "7.25")]       # 2025: two staggered sub-columns
        cells.append([f"p{n}"])
        rows.append(cells)
    text += [_t("br", 349, 431, 110, "(226.08) (2721.53)")]
    rows.append([[], ["br"], []])
    page = {"page": 5, "width": 595, "height": 842, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [[[], ["y1"], ["y2"]]], "rows": rows}
    got = tables.columns(block, page)
    assert got["bands"] == 3 and got["bands_joined_under_headers"]
    assert all(len(r) == 3 for r in block["rows"])
    assert [r[2] for r in block["rows"][:4]] == [["p0"], ["p1"], ["p2"], ["p3"]]


def test_a_columns_own_header_wrapped_over_lines_stays_in_one_header_row():
    page = _page()
    page["text"] += [_t("f1", 220, 280, 8, "Face Value"), _t("f2", 220, 280, 18, "(Fully Paid"), _t("f3", 220, 280, 28, "otherwise)")]
    page["text"] = [t for t in page["text"] if t["id"] not in ("h3", "h4", "h5", "h6")] + [
        _t("h3", 300, 360, 30), _t("h4", 380, 420, 30), _t("h5", 480, 540, 30), _t("h6", 560, 600, 30)]
    block = {"type": "table", "title_ids": [], "ids": [],
             "header_rows": [[[], ["f1", "f2", "f3"], ["h1", "h3"], ["h4"], ["h2", "h5"], ["h6"]]],
             "rows": [[["a1"], [], ["a2"], ["a3"], ["a4"], ["a5"]], [["b1"], [], ["b2"], ["b3"], ["b4"], ["b5"]]]}
    page["text"] = [t for t in page["text"] if t["id"] not in ("a1", "b1")] + [_t("a1", 40, 150, 55), _t("b1", 40, 150, 70)]
    got = tables.columns(block, page)
    assert got["header_tiers_split"] == 1
    top, low = block["header_rows"]
    assert {"f1", "f2", "f3"} <= {i for c in top for i in c} and not any(set(c) & {"f1", "f2", "f3"} for c in low)
    assert {"h3", "h4", "h5", "h6"} <= {i for c in low for i in c}


def test_a_tile_row_whose_label_is_set_in_its_own_style_stays_one_row():
    text = [{**_t("l1", 602, 630, 134, "Retail"), "bold": True, "colour": "#ffffff"},
            {**_t("l2", 605, 627, 152, "Tech"), "bold": True, "colour": "#ffffff"},
            _t("d1", 660, 872, 121, "• App for online ordering with"), _t("d2", 669, 722, 134, "top outlets"),
            _t("d3", 660, 822, 149, "• Virtual Salesman App"), _t("d4", 669, 831, 162, "ordering"),
            {**_t("l3", 606, 626, 205, "POS"), "bold": True, "colour": "#ffffff"}, _t("d5", 665, 878, 205, "AI driven offers")]
    pic = lambda i, b: {"id": i, "bbox": b, "xref": 1, "pixels": [9, 9]}  # noqa: E731
    page = {"page": 19, "width": 960, "height": 540, "text": text, "drawings": [],
            "images": [pic("t1", [579, 118, 652, 184]), pic("t2", [579, 181, 652, 246])]}
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [],
             "rows": [[["t1"], ["d1"]], [["l1", "l2"], ["d2", "d3"]], [[], ["d4"]], [["t2", "l3"], ["d5"]]]}
    tables.columns(block, page)
    assert block["rows"] == [[["l1", "l2"], ["d1", "d2", "d3", "d4"]], [["l3"], ["d5"]]]


def test_a_label_wrapped_in_another_style_stays_one_row_with_its_figures():
    # "PAID UP EQUITY SHARE CAPITAL (Ordinary Shares of 1/-" (bold) wraps onto "each)" (plain),
    # its figures set between the two lines
    page = _page()
    page["text"] += [{**_t("p1", 40, 200, 85, "PAID UP EQUITY SHARE CAPITAL (Ordinary Shares of 1/-"), "bold": True},
                     _t("p2", 330, 360, 89, "1253.05"), _t("p3", 395, 420, 89, "1252.71"), _t("p4", 40, 60, 93, "each)")]
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [],
             "rows": [[["a1"], ["a2"], ["a3"], ["a4"], ["a5"]], [["p1", "p4"], ["p2"], ["p3"], [], []]]}
    got = tables.columns(block, page)
    assert got["rows_split"] == 0
    assert block["rows"][1] == [["p1", "p4"], ["p2"], ["p3"], [], []]
    assert tables.wrapped_on("Changes in inventories of goods, Stock-in-", "Trade, work-in-progress")
    assert not tables.wrapped_on("Quoted", "Government Stock")


def test_figures_go_to_the_row_whose_label_is_printed_on_their_line():
    # a note's heading row given the figures printed on the next item's line; a total at the foot of
    # the page given to the "brought forward" row at the top, and that row's own figures left in no cell
    text = [_t("n1", 40, 200, 20, "3A. Property"), _t("l1", 40, 120, 32, "Land"), _t("l2", 300, 360, 32, "–"),
            _t("v1", 380, 420, 32, "1270.25"), _t("v2", 560, 600, 32, "1129.25"),
            _t("f1", 40, 160, 50, "Brought forward"), _t("f2", 380, 420, 50, "10455.01"), _t("f3", 560, 600, 50, "10819.06"),
            _t("i1", 40, 160, 62, "An item"), _t("i2", 300, 360, 62, "100"), _t("i3", 380, 420, 62, "30.75"),
            _t("i4", 480, 540, 62, "3,232"), _t("i5", 560, 600, 62, "29.33"),
            _t("c1", 40, 160, 180, "Carried over"), _t("c2", 380, 420, 180, "10657.72"), _t("c3", 560, 600, 180, "11150.82")]
    page = {"page": 1, "width": 640, "height": 200, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": ["p1-d1", "f2", "f3"], "header_rows": [],
             "rows": [[["n1"], [], ["v1"], [], ["v2"]],
                      [["l1"], ["l2"], [], [], []],
                      [["f1"], [], ["c2"], [], ["c3"]],
                      [["i1"], ["i2"], ["i3"], ["i4"], ["i5"]],
                      [["c1"], [], [], [], []]]}
    got = tables.columns(block, page)
    assert got["figures_to_their_rows"] == 6
    assert block["rows"] == [[["n1"], [], [], [], []],
                             [["l1"], ["l2"], ["v1"], [], ["v2"]],
                             [["f1"], [], ["f2"], [], ["f3"]],
                             [["i1"], ["i2"], ["i3"], ["i4"], ["i5"]],
                             [["c1"], [], ["c2"], [], ["c3"]]]
    assert block["ids"] == ["p1-d1"]


def test_a_figure_on_its_own_rows_line_or_into_a_filled_cell_stays():
    text = [_t("a1", 40, 160, 20, "First"), _t("a2", 380, 420, 20, "1.0"), _t("a3", 560, 600, 20, "2.0"),
            _t("b1", 40, 160, 32, "Second"), _t("b2", 380, 420, 32, "3.0"), _t("b3", 560, 600, 32, "4.0"),
            _t("x1", 380, 420, 32, "9.9")]       # (printed on the second row's line, whose cell is taken)
    page = {"page": 1, "width": 640, "height": 200, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [],
             "rows": [[["a1"], ["a2", "x1"], ["a3"]], [["b1"], ["b2"], ["b3"]]]}
    got = tables.columns(block, page)
    assert "figures_to_their_rows" not in got
    assert block["rows"] == [[["a1"], ["a2", "x1"], ["a3"]], [["b1"], ["b2"], ["b3"]]]


def test_figures_in_the_first_cell_label_no_row():
    # a staircase of shares over a baseline of years, labelled as a table: "2020" is on the line of
    # the first row's "2000", but that row's first cell holds figures, not a label
    text = [_t("a1", 40, 70, 60, "28%"), _t("a2", 40, 70, 100, "2000"), _t("b1", 140, 170, 60, "31%"),
            _t("b2", 140, 170, 80, "2010"), _t("c1", 240, 270, 40, "35%"), _t("c2", 240, 270, 100, "2020")]
    page = {"page": 1, "width": 640, "height": 200, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [],
             "rows": [[["a1", "a2"], ["b1"], []], [[], ["b2"], ["c1", "c2"]]]}
    got = tables.columns(block, page)
    assert got["bands"] == 3 and "figures_to_their_rows" not in got
    assert block["rows"] == [[["a1", "a2"], ["b1"], []], [[], ["b2"], ["c1", "c2"]]]


def test_a_header_over_two_columns_keeps_the_lines_stacked_on_it_in_print_order():
    # "As at" (set right, over the date's end), "31st March, 2026" over Current | Non-Current, and
    # its unit under it: one header over both columns, read top to bottom, not cut by columns
    text = [_t("h1", 410, 433, 117, "As at"), _t("h2", 363, 430, 127, "31st March, 2026"), _t("h3", 381, 430, 137, "(₹ in Crores)"),
            _t("h4", 516, 538, 117, "As at"), _t("h5", 470, 536, 127, "31st March, 2025"), _t("h6", 489, 536, 137, "(₹ in Crores)"),
            _t("s1", 345, 380, 157, "Current"), _t("s2", 392, 440, 157, "Non-Current"), _t("s3", 452, 488, 157, "Current"),
            _t("s4", 500, 550, 157, "Non-Current"),
            _t("a1", 40, 200, 175, "Security deposits"), _t("a2", 350, 380, 175, "1.0"), _t("a3", 400, 440, 175, "2.0"),
            _t("a4", 455, 488, 175, "3.0"), _t("a5", 510, 550, 175, "4.0")]
    page = {"page": 1, "width": 640, "height": 200, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [],
             "header_rows": [[[], ["h2", "h1", "h3"], ["h5", "h4", "h6"]], [[], ["s1"], ["s2"], ["s3"], ["s4"]]],
             "rows": [[["a1"], ["a2"], ["a3"], ["a4"], ["a5"]]]}
    got = tables.columns(block, page)
    assert "header_tiers_split" not in got
    assert block["header_rows"][0] == [[], ["h1", "h2", "h3"], [], ["h4", "h5", "h6"], []]
    assert block["header_spans"] == [[0, 1, 2], [0, 3, 2]]


def test_a_note_number_in_its_own_printed_column_stays_in_that_column():
    # labels | Note | 2026 | 2025, a long label reaching to the notes' left edge: the notes are a column
    text = [_t("h1", 241, 259, 10, "Note"), _t("h2", 314, 351, 10, "2026"), _t("h3", 456, 492, 10, "2025"),
            _t("a1", 48, 182, 30, "(a) Property"), _t("a2", 245, 256, 30, "3A"), _t("a3", 314, 351, 30, "16501.73"),
            _t("a4", 456, 492, 30, "16446.08"),
            _t("b1", 48, 157, 42, "(b) Capital work"), _t("b2", 245, 256, 42, "3B"), _t("b3", 319, 351, 42, "1472.56"),
            _t("b4", 461, 492, 42, "1067.79"),
            _t("c1", 77, 244, 54, "(B) total outstanding dues of creditors"), _t("c2", 319, 351, 54, "4925.93"),
            _t("c3", 461, 492, 54, "4311.67")]
    page = {"page": 1, "width": 595, "height": 200, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [[["h1"], ["h2"], ["h3"]]],
             "rows": [[["a1", "a2"], ["a3"], ["a4"]], [["b1", "b2"], ["b3"], ["b4"]], [["c1"], ["c2"], ["c3"]]]}
    got = tables.columns(block, page)
    assert got["bands"] == 4
    assert block["header_rows"] == [[[], ["h1"], ["h2"], ["h3"]]]
    assert block["rows"] == [[["a1"], ["a2"], ["a3"], ["a4"]], [["b1"], ["b2"], ["b3"], ["b4"]], [["c1"], [], ["c2"], ["c3"]]]
    assert block["note_columns"] == [1] and got["note_column"] == 1


def test_a_header_centred_over_the_labels_heads_no_column_of_its_own():
    # "Particulars" centred over labels set as a mark and its words: the labels stay one column
    text = [_t("h1", 90, 140, 10, "Particulars"), _t("h2", 314, 351, 10, "2026"),
            _t("a1", 48, 62, 30, "(a)"), _t("a2", 65, 170, 30, "Revenue from operations"), _t("a3", 314, 351, 30, "1.0"),
            _t("b1", 48, 62, 42, "(b)"), _t("b2", 66, 162, 42, "Other income"), _t("b3", 314, 351, 42, "2.0"),
            _t("c1", 48, 62, 54, "(c)"), _t("c2", 66, 164, 54, "Total income"), _t("c3", 314, 351, 54, "3.0")]
    page = {"page": 1, "width": 595, "height": 200, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [[["h1"], ["h2"]]],
             "rows": [[["a1", "a2"], ["a3"]], [["b1", "b2"], ["b3"]], [["c1", "c2"], ["c3"]]]}
    got = tables.columns(block, page)
    assert got["bands"] == 2 and "note_columns" not in block
    assert block["rows"] == [[["a1", "a2"], ["a3"]], [["b1", "b2"], ["b3"]], [["c1", "c2"], ["c3"]]]


def test_a_years_header_over_figures_in_the_labels_band_heads_no_note_column():
    # labels and eleven years of figures merged into the first band (a chart's numbers): the last
    # year's header over its figures is no "Note" header (figures stand left of it, not a label)
    text = [_t("h1", 4, 122, 10, "Financials snapshot"), _t("h2", 145, 173, 10, "FY08"), _t("h3", 545, 574, 10, "FY18"),
            _t("h4", 592, 621, 10, "FY19")]
    rows = []
    for k, (label, y) in enumerate((("Loans booked", 30), ("Customer franchise", 42), ("AUM", 54))):
        text += [_t(f"r{k}a", 4, 111, y, label), _t(f"r{k}b", 153, 169, y, "1.0"), _t(f"r{k}c", 507, 530, y, "10.1"),
                 _t(f"r{k}d", 550, 574, y, "15.3"), _t(f"r{k}e", 597, 620, y, "23.5")]
        rows.append([[f"r{k}a", f"r{k}b", f"r{k}c", f"r{k}d"], [f"r{k}e"]])
    # (one row's years read as one line, over all their columns: the band stays one)
    text += [_t("r9a", 4, 90, 66, "Total income"), _t("r9b", 95, 574, 66, "503 599 916 1,406 2,172 3,110"),
             _t("r9e", 594, 623, 66, "18,500")]
    rows.append([["r9a", "r9b"], ["r9e"]])
    page = {"page": 1, "width": 960, "height": 200, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [], "header_rows": [[["h1", "h2", "h3"], ["h4"]]], "rows": rows}
    got = tables.columns(block, page)
    assert got["bands"] == 2


def test_a_unit_set_level_with_a_sub_columns_name_heads_that_column_not_the_year_over_both():
    # (FY26 standalone p29: the labels gave "(₹ in Crores)" to the year's header row and "Number" to
    # the next; printed side by side under the year, each heads its own column, as on p28)
    text = [_t("h1", 335, 427, 128, "As at 31st March, 2026"), _t("h2", 404, 421, 146, "(₹ in"), _t("h3", 397, 427, 157, "Crores)"),
            _t("h4", 446, 534, 128, "As at 31st March, 2025"), _t("h5", 512, 528, 146, "(₹ in"), _t("h6", 506, 534, 157, "Crores)"),
            _t("n1", 341, 373, 151, "Number"), _t("n2", 451, 481, 152, "Number"),
            _t("a1", 61, 170, 180, "Kotak Mahindra Mutual Fund"), _t("a2", 332, 382, 180, "23,75,47,122"), _t("a3", 399, 430, 180, "1107.13"),
            _t("a4", 440, 489, 180, "23,75,47,122"), _t("a5", 507, 538, 180, "1036.62")]
    page = {"page": 29, "width": 595, "height": 842, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [],
             "header_rows": [[[], ["h1", "h2", "h3"], ["h4", "h5", "h6"]], [[], ["n1"], ["n2"]]],
             "rows": [[["a1"], ["a2"], ["a3"], ["a4"], ["a5"]]]}
    tables.columns(block, page)
    assert block["header_rows"] == [[[], ["h1"], [], ["h4"], []], [[], ["n1"], ["h2", "h3"], ["n2"], ["h5", "h6"]]]
    assert block["header_spans"] == [[0, 1, 2], [0, 3, 2]]


def test_a_header_line_split_off_a_years_row_level_with_the_names_row_joins_it():
    # (the statements' p15: "Particulars" read with the years' row, printed level with the columns'
    # names under the years: one names row, not a row of its own between them)
    text = [_t("y1", 210, 300, 621, "As at 31st March, 2025"), _t("y2", 388, 478, 621, "As at 31st March, 2026"),
            _t("p1", 55, 85, 658, "Particulars"),
            _t("n1", 193, 228, 658, "Gross Block"), _t("n2", 289, 317, 658, "Net Block"),
            _t("n3", 371, 406, 658, "Gross Block"), _t("n4", 467, 495, 658, "Net Block"),
            _t("a1", 55, 120, 680, "Land"), _t("a2", 200, 228, 680, "1.48"), _t("a3", 290, 317, 680, "1.48"),
            _t("a4", 380, 406, 680, "1.48"), _t("a5", 470, 495, 680, "1.48")]
    page = {"page": 15, "width": 595, "height": 842, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [],
             "header_rows": [[["p1"], ["y1"], ["y2"]], [[], ["n1"], ["n2"], ["n3"], ["n4"]]],
             "rows": [[["a1"], ["a2"], ["a3"], ["a4"], ["a5"]]]}
    got = tables.columns(block, page)
    assert got["header_tiers_split"] == 1
    assert block["header_rows"] == [[[], ["y1"], [], ["y2"], []], [["p1"], ["n1"], ["n2"], ["n3"], ["n4"]]]


def test_a_years_header_centred_over_three_sub_columns_spans_all_three():
    # (the AR's p15 operating-lease table: "As at 31st March, 2025" printed centred over Gross Block,
    # Accumulated Depreciation and Net Block reaches over the first two only; "2025" heads the
    # Depreciation Charge column alone)
    t = lambda i, x0, x1, y, s="x": {**_t(i, x0, x1, y, s), "bbox": [x0, y, x1, y + 9]}  # noqa: E731
    text = [t("y1", 222, 288, 621, "As at 31st March, 2025"), t("y2", 335, 349, 621, "2025"),
            t("y3", 400, 466, 621, "As at 31st March, 2026"), t("y4", 513, 527, 621, "2026"),
            t("n0", 55, 85, 658, "Particulars"), t("n1", 193, 228, 658, "Gross Block"), t("n2", 235, 272, 658, "Accumulated"),
            t("n3", 289, 317, 658, "Net Block"), t("n4", 325, 361, 658, "Charge"), t("n5", 371, 406, 658, "Gross Block"),
            t("n6", 413, 450, 658, "Accumulated"), t("n7", 467, 495, 658, "Net Block"), t("n8", 503, 539, 658, "Charge")]
    rows = []
    for r, (y, vals) in enumerate(((676, [(215, 228), (269, 272), (304, 317), (358, 361), (393, 406), (447, 450), (482, 495), (536, 539)]),
                                   (690, [(208, 228), (260, 272), (301, 317), (349, 361), (390, 406), (438, 450), (479, 495), (527, 539)]))):
        text.append(t(f"r{r}l", 55, 81, y, "Land"))
        text += [t(f"r{r}v{c}", a, z, y, "1.48") for c, (a, z) in enumerate(vals)]
        rows.append([[f"r{r}l"]] + [[f"r{r}v{c}"] for c in range(8)])
    page = {"page": 15, "width": 595, "height": 842, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [],
             "header_rows": [[[], ["y1"], [], [], ["y2"], ["y3"], [], [], ["y4"]], [[f"n{c}"] for c in range(9)]], "rows": rows}
    tables.columns(block, page)
    assert block["header_spans"] == [[0, 1, 3], [0, 5, 3]]
    assert block["header_rows"][0] == [[], ["y1"], [], [], ["y2"], ["y3"], [], [], ["y4"]]


def test_a_header_set_over_its_two_columns_spans_no_more():
    # (a header centred over its own two columns keeps them, with a free named column beside it)
    page = _page()
    page["text"] = [x for x in page["text"] if x["id"] != "h2"]
    block = {"type": "table", "title_ids": [], "ids": [],
             "header_rows": [[[], ["h1"], [], [], []], [[], ["h3"], ["h4"], ["h5"], ["h6"]]],
             "rows": [[["a1"], ["a2"], ["a3"], ["a4"], ["a5"]], [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]]]}
    tables.columns(block, page)
    assert block["header_spans"] == [[0, 1, 2]]


def test_a_sub_columns_name_read_in_the_cell_of_the_column_beside_it_goes_under_its_own_header():
    # (the BRSR's p7 wages table: "No. (E)", printed under "Equal to Minimum Wage" level with "% (E/D)",
    # read in one cell with "Total (D)" beside it: it is a sub-column's name, in the lower header row,
    # not part of Total (D)'s wrapped header)
    text = [_t("c0", 55, 94, 432, "Category"), _t("y", 359, 517, 432, "FY 2024-25 (Previous Financial Year)"),
            _t("t1", 339, 360, 450, "Total"), _t("t2", 343, 356, 461, "(D)"),
            _t("e1", 395, 431, 450, "Equal to"), _t("e2", 380, 446, 461, "Minimum Wage"),
            _t("m1", 481, 521, 450, "More than"), _t("m2", 470, 532, 461, "Minimum Wage"),
            _t("n1", 386, 401, 479, "No."), _t("n2", 387, 399, 490, "(E)"), _t("p1", 434, 442, 479, "%"), _t("p2", 427, 449, 490, "(E/D)"),
            _t("n3", 475, 489, 479, "No."), _t("n4", 476, 488, 490, "(F)"), _t("p3", 522, 530, 479, "%"), _t("p4", 515, 537, 490, "(F/D)")]
    rows = []
    for r, (y, vals) in enumerate(((520, ["Permanent", "11,166", "0", "0%", "11,166", "100%"]),
                                   (535, ["Other than", "1,038", "0", "0%", "1,038", "100%"]))):
        spots = [(55, 103), (335, 364), (391, 396), (431, 445), (468, 496), (514, 537)]
        text += [_t(f"r{r}c{c}", a, z, y, v) for c, ((a, z), v) in enumerate(zip(spots, vals))]
        rows.append([[f"r{r}c{c}"] for c in range(6)])
    page = {"page": 7, "width": 595, "height": 842, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "title_ids": [], "ids": [],
             "header_rows": [[["c0"], ["y"]],
                             [[], ["t1", "t2", "n1", "n2"], ["p1", "p2"], ["e1", "e2", "n3", "n4"], ["m1", "m2", "p3", "p4"]]],
             "rows": rows}
    tables.columns(block, page)
    *_, upper, lower = block["header_rows"]
    assert lower[2] == ["n1", "n2"] and lower[3] == ["p1", "p2"]
    assert not {"n1", "n2"} & {i for c in upper for i in c}
    assert ["t1", "t2"] in upper


def _repeated_subcolumns(shift=0):
    # Two repeated sets of five column names. Each upper heading reaches just the middle three.
    centres = [100 + k * 40 for k in range(10)]
    names = ["First", "Second", "Third", "Fourth", "Total"]
    text = [_t("left", 10, 55, 30, "Item"),
            _t("one", 137 + shift, 223 + shift, 10, "First period"),
            _t("two", 337, 423, 10, "Second period")]
    text.extend(_t(f"h{k}", x - 12, x + 12, 30, names[k % 5]) for k, x in enumerate(centres))
    rows = []
    for r, y in enumerate([60, 80]):
        text.append(_t(f"r{r}", 10, 40, y, "Project"))
        text.extend(_t(f"v{r}-{k}", x - 4, x + 4, y, "12") for k, x in enumerate(centres))
        rows.append([[f"r{r}"]] + [[f"v{r}-{k}"] for k in range(len(centres))])
    page = {"page": 1, "width": 500, "height": 120, "text": text, "images": [], "drawings": []}
    block = {"type": "table", "header_rows": [[["one"], ["two"]], [["left"]] + [[f"h{k}"] for k in range(10)]], "rows": rows}
    tables.columns(block, page)
    return block


def test_repeated_named_subcolumns_fill_the_whole_group_under_each_centred_header():
    block = _repeated_subcolumns()
    assert block["header_spans"] == [[0, 1, 5], [0, 6, 5]]
    assert block["header_rows"][0] == [[], ["one"], [], [], [], [], ["two"], [], [], [], []]


def test_repeated_subcolumn_names_alone_do_not_extend_an_off_centre_header():
    block = _repeated_subcolumns(shift=20)
    assert all(span < 5 for _, _, span in block["header_spans"])


def _unequal_column_groups(group_shift=0, upper_y=10):
    # Eight depreciation columns and two net values. The stored reading gives their
    # column labels before the group names; their physical heights and centres disambiguate them.
    centres = [100 + k * 36 for k in range(10)]
    text = [_t("description", 12, 55, 30, "Particulars"),
            _t("depreciation", 190 + group_shift, 262 + group_shift, upper_y, "Depreciation and Amortization"),
            _t("net", 380, 432, upper_y, "Net Book Value")]
    names = ["Upto 2024", "For year", "Withdrawals", "Transferred", "Upto 2025",
             "For year", "Withdrawals", "Upto 2026", "As at 2026", "As at 2025"]
    text += [_t(f"c{k}", x - 10, x + 10, 30, names[k]) for k, x in enumerate(centres)]
    rows = []
    for r, y in enumerate([70, 85]):
        text.append(_t(f"r{r}", 10, 44, y, "Asset"))
        text += [_t(f"v{r}-{k}", x - 4, x + 4, y, "12") for k, x in enumerate(centres)]
        rows.append([[f"r{r}"]] + [[f"v{r}-{k}"] for k in range(10)])
    block = {"type": "table", "rows": rows,
             "header_rows": [[["description"]] + [[f"c{k}"] for k in range(10)], [["depreciation"], ["net"]]]}
    tables.columns(block, {"width": 460, "height": 100, "text": text, "drawings": []})
    return block


def test_unequal_centred_groups_precede_the_column_labels_and_cover_each_named_column():
    block = _unequal_column_groups()
    assert block["header_rows"][0] == [[], ["depreciation"], [], [], [], [], [], [], [], ["net"], []]
    assert block["header_spans"] == [[0, 1, 8], [0, 9, 2]]
    assert block["header_rows"][1] == [["description"]] + [[f"c{k}"] for k in range(10)]


def test_off_centre_or_lower_labels_do_not_become_a_parent_tier():
    for block in (_unequal_column_groups(group_shift=11), _unequal_column_groups(upper_y=47)):
        assert block["header_rows"][0][1] == ["c0"]
        assert [0, 1, 8] not in block["header_spans"]
