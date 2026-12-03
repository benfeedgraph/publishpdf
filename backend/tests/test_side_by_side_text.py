"""Text set in separate boxes or columns side by side stays in its own box, and a value stays
with its own label, on design-led pages (app/render/elements.py):

  - lines PyMuPDF reads as one block but set in two tiles ("₹2,300 / billion / Contribution …"
    beside "100 / New Products / Launched") are two blocks, by their fills or by the gutter
    that runs on through what is set above them;
  - a label and its value on each of two rows stay one block (read across);
  - pieces stacked tight (a value over its label, a picture over its caption) are read together,
    whatever starts beside them; a grid of cells set alike is still read row by row;
  - a caption's wrapped lines on a picture are one label.

Pure-function tests: no PDF, no database."""

from __future__ import annotations

from app.render.elements import Element, _join_captions, _side_by_side, reading_order


def _line(x0, y0, x1, y1, text, size):
    return {"bbox": (x0, y0, x1, y1), "spans": [{"size": size, "text": text, "flags": 0, "font": "Helv", "color": 0}]}


def _block(lines):
    return {"type": 0, "lines": lines,
            "bbox": (min(l["bbox"][0] for l in lines), min(l["bbox"][1] for l in lines),
                     max(l["bbox"][2] for l in lines), max(l["bbox"][3] for l in lines))}


def _texts(blocks):
    return sorted(" ".join(sp["text"] for ln in b["lines"] for sp in ln["spans"]) for b in blocks)


# Two tiles of the sustainability report's "Economic" panel, read by PyMuPDF as one block: a
# value set at 34 pt, its label at 10 pt, a 33 pt gutter between the tiles (narrower than 3 em of
# the big type, which is what kept them together).
TILES = [_line(454, 261, 511, 300, "100", 34), _line(454, 298, 521, 309, "New Products", 10),
         _line(454, 310, 499, 321, "Launched", 10), _line(306, 263, 421, 302, "₹2,300", 34),
         _line(306, 297, 386, 336, "billion", 34), _line(306, 333, 378, 345, "Contribution to", 10),
         _line(306, 345, 395, 357, "National Exchequer", 10)]


def test_two_tiles_on_their_own_fills_are_two_blocks():
    fills = [((300, 250, 445, 375), "#45559c"), ((447, 250, 530, 375), "#45559c")]
    out = _side_by_side(_block(TILES), fills=fills)
    assert _texts(out) == ["100 New Products Launched", "₹2,300 billion Contribution to National Exchequer"]


def test_a_gutter_running_on_through_the_lines_above_splits_the_block():
    # no fills; "Over" and "Nearly" are set right above each tile, on each side of the gap
    around = [((306, 253, 328, 264), 1), ((454, 253, 484, 264), 1)]
    out = _side_by_side(_block(TILES), around=around)
    assert _texts(out) == ["100 New Products Launched", "₹2,300 billion Contribution to National Exchequer"]


def test_labels_under_two_logos_are_two_blocks():
    # "No.1 In Branded Atta" | "No.1 In Cream Biscuits", one row, each under its own logo
    blk = _block([_line(38, 190, 162, 208, "No.1 In Branded Atta", 12), _line(178, 193, 309, 211, "No.1 In Cream Biscuits", 12)])
    logos = [((45, 131, 155, 175), None), ((218, 128, 293, 180), None)]
    assert len(_side_by_side(blk, around=logos)) == 2
    # with a line above running across the gap there is no gutter: one block, as before
    across = [((30, 170, 320, 182), 7)]
    assert len(_side_by_side(blk, around=across)) == 1


def test_a_label_and_its_value_on_each_row_stay_one_block():
    blk = _block([_line(40, 100, 110, 110, "Gross Revenue", 10), _line(130, 99, 170, 111, "808", 10),
                  _line(40, 115, 80, 125, "EBITDA", 10), _line(130, 114, 170, 126, "200", 10)])
    fills = [((35, 95, 115, 130), "#eeeeee"), ((125, 95, 175, 130), "#dddddd")]
    assert len(_side_by_side(blk, fills=fills)) == 1


def test_lines_of_one_paragraph_are_never_split():
    blk = _block([_line(40, 100, 300, 110, "The company grew its revenue", 10),
                  _line(40, 112, 280, 122, "across every segment this year", 10)])
    assert len(_side_by_side(blk, fills=[((35, 95, 305, 125), "#ffffff")])) == 1


def _t(id, box, text, size=10.0, bold=False):
    return Element(id, "text", box, text=text, html=text, size=size, bold=bold, safe=True)


def test_a_value_is_read_with_the_label_under_it_not_the_tile_beside_it():
    value = _t("v", (924, 378, 1043, 408), "270 million", 26, True)
    label = _t("l", (924, 407, 1062, 443), "Person-days Employment Generated through Social and Farm Forestry Initiatives")
    other = _t("o", (660, 385, 752, 450), "61 Units with Zero On-site Lost Time Accident Performance")
    order = [e.id for e in reading_order([value, other, label])]
    assert order.index("l") == order.index("v") + 1           # the tile beside it, on the same row, reads before it
    assert order == ["o", "v", "l"]


def test_a_picture_is_read_with_the_caption_under_it():
    yippee = Element("p7", "picture", (47, 382, 138, 425))
    mangaldeep = Element("p6", "picture", (189, 392, 293, 411))
    dhoop = _t("t5", (204, 423, 301, 456), "No.1 In Dhoop No.2 in Agarbatti", 12)
    noodles = _t("t6", (46, 433, 142, 451), "No.2 In Noodles", 12)
    order = [e.id for e in reading_order([yippee, mangaldeep, dhoop, noodles])]
    assert order.index("t6") == order.index("p7") + 1 and order.index("t5") == order.index("p6") + 1


def test_a_grid_of_cells_set_alike_is_read_row_by_row():
    cells = [_t("r1a", (40, 100, 100, 110), "Revenue"), _t("r1b", (140, 100, 180, 110), "Up 10%"),
             _t("r2a", (40, 113, 100, 123), "EBITDA"), _t("r2b", (140, 113, 180, 123), "Up 12%")]
    assert [e.id for e in reading_order(cells)] == ["r1a", "r1b", "r2a", "r2b"]


def test_pieces_far_apart_keep_top_to_bottom_order():
    a = _t("a", (40, 100, 200, 110), "First")
    b = _t("b", (300, 105, 400, 115), "Beside")
    c = _t("c", (40, 160, 200, 170), "Later")
    assert [e.id for e in reading_order([c, b, a])] == ["a", "b", "c"]


def test_a_captions_two_lines_on_a_picture_are_one_label():
    labels = [_t("l1", (117, 830, 200, 840), "River Sub-basin", 7), _t("l2", (420, 830, 520, 840), "Maternal, Child Health", 7),
              _t("l3", (125, 840, 190, 850), "Rejuvenation", 7), _t("l4", (440, 840, 500, 850), "& Nutrition", 7),
              _t("n1", (300, 800, 320, 808), "12.5", 7), _t("n2", (300, 809, 320, 817), "13.1", 7)]
    texts = [e.text for e in reading_order(_join_captions(labels))]
    assert "River Sub-basin Rejuvenation" in texts and "Maternal, Child Health & Nutrition" in texts
    assert "12.5" in texts and "13.1" in texts


def test_a_region_no_cut_divides_reads_a_value_with_its_label():
    from app.render.web_layout import xy_cut
    value = _t("v", (924, 378, 1043, 408), "270 million", 26, True)
    label = _t("l", (924, 407, 1062, 443), "Person-days Employment Generated through Social and Farm Forestry Initiatives")
    other = _t("o", (660, 385, 752, 450), "61 Units with Zero On-site Lost Time Accident Performance")
    leaf = xy_cut([other, label, value], depth=13)["leaf"]
    assert [e.id for e in leaf] == ["o", "v", "l"]


def _on(id, box, text, panel, size=9.0, safe=True):
    e = _t(id, box, text, size)
    e.safe = safe
    e.meta["panel_box"] = panel
    return e


def test_panels_set_one_above_another_are_read_band_by_band():
    from app.render.web_layout import xy_cut, _flat
    inputs, activities, outcomes = (30, 125, 760, 245), (30, 250, 760, 400), (30, 402, 580, 545)
    els = [_on("i1", (57, 164, 160, 230), "Financial ₹699+ billion Shareholders' Funds", inputs),
           _on("i2", (303, 164, 385, 230), "Intellectual ₹9.34 billion R&D Spend", inputs),
           _on("a1", (237, 327, 367, 345), "Business Activities", activities, 16.0),
           _on("a2", (68, 371, 152, 397), "Multiple Drivers of Growth", activities),
           _on("o1", (57, 420, 135, 470), "₹267.68 billion PBT", outcomes),
           _on("o2", (303, 420, 367, 470), "Nearly 100 New Product Launches", outcomes)]
    order = [e.id for e in _flat(xy_cut(els))]
    assert order.index("a1") > max(order.index("i1"), order.index("i2"))
    assert min(order.index("o1"), order.index("o2")) > max(order.index("a1"), order.index("a2"))


def test_a_line_kept_as_a_crop_is_not_run_into_the_text_under_it():
    from app.render.web_layout import _Builder
    crop = _on("c", (646, 623, 745, 672), "~7.6 million tCO2e GHG Removals", None, safe=False)
    text = _on("t", (646, 680, 736, 717), ">67 million kl Rainwater Harvesting Potential Created", None)
    assert [[e.id for e in r] for r in _Builder([crop, text]).runs([crop, text])] == [["c"], ["t"]]


def test_a_small_table_set_as_loose_lines_is_read_row_by_row():
    from app.render.elements import _join_wrapped, _rows_across
    els = [_t("n1", (28, 439, 98, 456), "Revenue:", 17, True), _t("n2", (34, 467, 89, 484), "Results:", 17, True),
           _t("a1", (117, 440, 156, 457), "+16%", 17, True), _t("b1", (221, 440, 259, 457), "+19%", 17, True),
           _t("a2", (117, 469, 156, 486), "+28%", 17, True), _t("b2", (221, 469, 259, 486), "+31%", 17, True)]
    out = _join_wrapped(_rows_across(els))
    assert sorted(e.text for e in out) == ["Results: +28% +31%", "Revenue: +16% +19%"]
    # two lists of words side by side are left as they are
    words = [_t("n1", (28, 439, 98, 456), "Revenue:"), _t("n2", (34, 467, 89, 484), "Results:"),
             _t("w1", (117, 440, 196, 457), "Biscuits"), _t("w2", (117, 469, 186, 486), "Noodles")]
    assert len(_rows_across(words)) == 4


def test_a_row_name_set_a_little_lower_than_its_values_is_read_first():
    vals = [_t("a", (432, 241, 479, 259), "▲ 16%", 16, True), _t("b", (713, 241, 760, 259), "▲ 19%", 16, True)]
    name = _t("n", (104, 243.4, 255, 259), "FMCG Others Segment", 16, True)
    assert [e.id for e in reading_order(vals + [name])] == ["n", "a", "b"]
