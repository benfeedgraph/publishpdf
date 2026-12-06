"""Round 11 (hx): the words laid over a cut-out that holds panels side by side read panel by panel.

  - two panels side by side under a title box that spans both (a slide's "Over 2 times …" beside
    "As part of its 2030 Goals … 4 times …"): the title, then the left panel whole, then the right
    one — never a line of one panel then the line of its neighbour set at the same height;
  - six boxes in two rows of three: box by box, left to right, then the next row;
  - a table's columns (rows that line up one to one), a single paragraph, or labels with no clear
    gutter between them keep the row order.
"""

from __future__ import annotations

from app.render.pages import Piece, overlay_order, panel_order


def _p(x0, x1, base, text, size=12.0):
    return Piece(x0, x1, base, size, 0, "sans", 400, False, "sans", text)


def _texts(ps):
    return [q.text for q in ps]


def _two_panels():
    title = [_p(130, 350, 60, "Carbon Positive for"), _p(130, 300, 110, "15 years", 40), _p(130, 210, 140, "in a row")]
    target = [_p(470, 530, 180, "Target")]
    left = [_p(10, 60, 215, "Over"), _p(10, 170, 262, "2 times", 40), _p(10, 230, 298, "The amount of carbon"),
            _p(10, 225, 315, "emissions from operations"), _p(10, 220, 347, "its Social Forestry"),
            _p(10, 100, 365, "Initiatives")]
    right = [_p(280, 460, 215, "As part of its 2030"), _p(280, 450, 232, "Goals ITC is committed"),
             _p(280, 470, 250, "to achieving sequestration"), _p(280, 340, 268, "of over"),
             _p(280, 440, 310, "4 times", 40), _p(280, 450, 347, "The CO2 emissions from"),
             _p(280, 420, 366, "operations by 2030")]
    return title, target, left, right


def test_two_panels_under_a_spanning_title_read_panel_by_panel():
    title, target, left, right = _two_panels()
    got = _texts(overlay_order(title + target + left + right))
    assert got == _texts(title + left + target + right)


def test_six_boxes_in_two_rows_read_box_by_box():
    boxes = []
    for r, top in enumerate((220, 420)):
        for c, x in enumerate((30, 270, 510)):
            n = 2 + (r + c) % 3            # boxes of two to four lines, centred: their lines don't line up
            off = (4 - n) * 9
            boxes.append([_p(x, x + 190, top + off + 18 * k, f"box{r}{c} line{k} of its text") for k in range(n)])
    flat = [q for b in boxes for q in b]
    got = _texts(overlay_order(flat))
    assert got == _texts(flat)


def test_a_table_keeps_the_row_order():
    rows = [("Revenue", "100", "120"), ("EBITDA", "40", "52"), ("PAT", "30", "36")]
    ps = [q for k, (a, b, c) in enumerate(rows) for q in (_p(10, 90, 100 + 20 * k, a), _p(200, 230, 100 + 20 * k, b),
                                                           _p(300, 330, 100 + 20 * k, c))]
    assert panel_order(ps) is None
    assert _texts(overlay_order(ps)) == [t for r in rows for t in r]
    # a contents list: entries, some wrapped onto a second line, their page numbers level with them
    entries = [("Board of Directors", "01"), ("Report on Corporate Governance", "12"), ("(including information)", None),
               ("Report of the Board &", "38"), ("Management Discussion", None), ("Balance Sheet", "130")]
    ps = [q for k, (a, b) in enumerate(entries)
          for q in [_p(10, 250, 100 + 20 * k, a)] + ([_p(400, 420, 100 + 20 * k, b)] if b else [])]
    assert panel_order(ps) is None


def test_a_paragraph_and_loose_labels_keep_the_row_order():
    para = [_p(10, 400, 100 + 16 * k, f"line {k}") for k in range(5)]
    assert panel_order(para) is None
    # labels side by side, one row each (a strip of names): no panels of two rows or more
    labels = [_p(10 + 120 * k, 90 + 120 * k, 200, f"name {k}") for k in range(4)] + [_p(10, 300, 230, "a caption under them")]
    assert panel_order(labels) is None


def test_two_blocks_of_text_set_level_read_block_by_block():
    # a slide's two captions, left and right of a graphic, their lines level with each other: not a table
    # (no column of cells), each read whole
    left = [_p(40, 245, 335, "Execution Speed & Agility", 14), _p(55, 245, 368, "Over 30 interventions implemented", 11),
            _p(100, 245, 385, "within a short span of time", 11)]
    right = [_p(620, 810, 330, "Re-architecting portfolio", 14), _p(615, 760, 370, "Insight | Innovation |", 11),
             _p(615, 810, 387, "Introduction of value accretive offers", 11)]
    assert _texts(overlay_order(right + left)) == _texts(left + right)


def test_a_chart_in_groups_of_bars_stays_one_chart():
    # values, margins and years over five bars set in two groups (a wide space between them): cells only,
    # no line of text — one chart, read as before
    ps = []
    for k, (m, v, fy) in enumerate((("5.4%", "49", "FY17"), ("4.3%", "122", "FY18"), ("1.9%", "173", "FY19"),
                                    ("9.2%", "256", "FY20"), ("7.7%", "326", "FY21"))):
        x = 40 + 60 * k + (80 if k >= 3 else 0)
        ps += [_p(x, x + 30, 100, m), _p(x, x + 25, 200 - 15 * k, v), _p(x, x + 30, 260, fy)]
    assert panel_order(ps) is None


def test_a_chart_with_a_legend_under_two_groups_of_bars_stays_one_chart():
    # the legend's words under the bars ("Segment EBITDA (Rs. cr.)" under the first three): still a chart
    ps = []
    for k, (m, v, fy) in enumerate((("1.9%", "49", "FY17"), ("4.3%", "122", "FY18"), ("5.4%", "173", "FY19"),
                                    ("7.7%", "256", "FY20"), ("9.2%", "326", "FY21"))):
        x = 40 + 60 * k
        ps += [_p(x, x + 30, 150 - 10 * k, m), _p(x, x + 25, 200, v), _p(x, x + 30, 230, fy)]
    ps += [_p(40, 200, 260, "Segment EBITDA (Rs. cr.)"), _p(230, 330, 260, "Segment Margin%")]
    assert panel_order(ps) is None


def test_a_note_at_the_foot_is_read_after_the_panels_not_inside_one():
    # a diagram's labels on the left (ending far above the foot), a box of text on the right, and a
    # note set at the foot under the diagram: the note is read last, as printed
    left = [_p(60, 200, 150, "Purposeful Innovation of brands"), _p(60, 200, 250, "Levers of Margin Expansion"),
            _p(60, 200, 370, "Supply Chain Efficiencies here")]
    right = [_p(400, 700, 300, "EBITDA up 44% in FY21 for the business"), _p(400, 700, 318, "Margins up ~500 bps since FY18 now"),
             _p(400, 700, 470, "Source: the company's own reports")]
    note = [_p(10, 150, 497, "* Excl. LRBD, ESPB, Sunrise", 9)]
    assert _texts(overlay_order(note + right + left)) == _texts(left + right + note)
