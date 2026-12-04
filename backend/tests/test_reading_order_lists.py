"""Reading order and lists follow the PDF (app/extraction/layout.py, app/extraction/pdf.py,
app/render/elements.py, app/render/ai_layout.py):

  - a panel the PDF draws (a framed or filled box) is read whole: two grey panels side by side
    are read panel by panel, never line by line across both (text pages and web pages alike);
  - a list set in columns (a point opening on each side of the gap, line after line) is read
    column by column, and a bullet's indent before its text is no column gutter;
  - a picture has one title, the line nearest over it: a list's points above a chart stay in
    their order, never pulled down to the chart one by one;
  - a list dash the font draws under a combining stroke's code, or sets as a minus sign, marks
    its line as a point;
  - a line that ends short (the next line's first word would have fitted on it) ends its
    paragraph: definitions and notes set one a line stay one a line; wrapped lines stay one
    paragraph;
  - the AI layout groups the page's elements but never re-orders them.

Pure-function tests on word boxes and element lists: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word, lead_list_mark, list_mark
from app.render import ai_layout
from app.render import elements as E

W, H = 960.0, 540.0
BODY = 16.0


def word(text, x, y, *, size=BODY, bold=False):
    return Word(text, (x, y, x + 0.5 * size * len(text), y + size), 1.0, size, bold)


def line(text, x, y, *, size=BODY, bold=False):
    out, cx = [], x
    for t in text.split():
        out.append(word(t, cx, y, size=size, bold=bold))
        cx += 0.5 * size * len(t) + 0.3 * size
    return out


def page(words, *, boxes=(), images=()):
    return PageData(1, W, H, "text_layer", words, "usable text layer", image_regions=list(images),
                    boxes=list(boxes))


def texts(els):
    return [layout._text(e) for e in els if isinstance(e, layout.TextEl)]


def test_two_panels_side_by_side_are_read_panel_by_panel():
    left = line("▪ Global growth remains below trend", 50, 380) + \
        line("▪ Energy shock offset by tech momentum", 50, 410) + \
        line("- Heightened uncertainty from conflict", 72, 450) + \
        line("▪ Geopolitical risks remain", 50, 490)
    right = line("▪ Real GDP growth expected at 6.4%", 570, 412) + \
        line("▪ Key monitorable: West Asia disruptions", 570, 440)
    els = layout.analyse_page(page(left + right, boxes=[(36, 370, 523, 511), (556, 370, 924, 511)]), set(), BODY)
    got = texts(els)
    assert [t.split()[1] for t in got] == ["Global", "Energy", "Heightened", "Geopolitical", "Real", "Key"]
    # the sub-point stays under its own parent, one level deeper
    lv = {layout._text(e).split()[1]: e.list_level for e in els if isinstance(e, layout.TextEl)}
    assert lv["Heightened"] == lv["Energy"] + 1 and lv["Key"] == lv["Real"]


def test_without_their_frames_the_same_lines_read_down_the_page():
    left = line("▪ Global growth remains below trend", 50, 380) + line("▪ Energy shock offset", 50, 410)
    right = line("▪ Real GDP growth expected at 6.4%", 570, 395)
    got = [t.split()[1] for t in texts(layout.analyse_page(page(left + right), set(), BODY))]
    assert got == ["Global", "Real", "Energy"]


def test_a_list_set_in_columns_reads_column_by_column():
    words = []
    for k, (a, b, c) in enumerate([("Gold Flake", "Classic Longs", "Wave Deluxe"),
                                   ("Classic", "Gold Longs", "Indie Deluxe"),
                                   ("Bristol", "Club Longs", "Flake Premium")]):
        y = 100 + 40 * k
        # the bullet's indent (23 pt) is wider than the gap that splits a line's pieces
        words += [word("•", 60, y), *line(a, 83, y), word("•", 350, y), *line(b, 373, y),
                  word("•", 630, y), *line(c, 653, y)]
    got = texts(layout.analyse_page(page(words), set(), BODY))
    assert got == ["• Gold Flake", "• Classic", "• Bristol", "• Classic Longs", "• Gold Longs", "• Club Longs",
                   "• Wave Deluxe", "• Indie Deluxe", "• Flake Premium"]


def test_a_list_over_a_chart_keeps_its_order():
    words = line("▪ EBITDA Margin expands 55 bps", 33, 88, size=20) + \
        line("- Sharp cost increase in fuel and packaging inputs amid conflict", 61, 127) + \
        line("• Strategic inventory covers", 82, 153) + \
        line("• Focused cost management initiatives and smart revenue management", 82, 178) + \
        line("- Trade and marketing investments sustained at competitive levels", 61, 212) + \
        line("Q1 Trends", 435, 244)
    els = layout.analyse_page(page(words, images=[(256, 263, 698, 511)]), set(), BODY)
    order = [layout._text(e).split()[1] if isinstance(e, layout.TextEl) else "chart" for e in els]
    assert order == ["EBITDA", "Sharp", "Strategic", "Focused", "Trade", "Trends", "chart"]


def test_a_combining_stroke_opening_a_line_is_its_list_dash():
    assert list_mark("̶") and lead_list_mark("̶ Dairy, Snacks") == 2
    words = line("▪ FMCG Others delivers robust performance", 15, 98, size=20)
    for k, t in enumerate(["Dairy and Snacks growth", "Atta performance tempered", "Strong rebound in Notebook sales"]):
        y = 159 + 40 * k
        words += [Word("̶", (49, y, 58, y + 18), 1.0, 18), *line(t, 72, y, size=18)]
    els = layout.analyse_page(page(words), set(), 18)
    got = [(layout._text(e).split()[1], e.list_level) for e in els if isinstance(e, layout.TextEl)]
    assert got == [("FMCG", 0), ("Dairy", 1), ("Atta", 1), ("Strong", 1)]


def test_a_minus_sign_is_a_list_dash_only_before_words():
    assert lead_list_mark("⁻ Sustained investments") == 2
    assert lead_list_mark("\u2212 12%") == 0 and lead_list_mark("\u221212") == 0
    assert lead_list_mark("\u2212Horizon 1") == 1         # set right against a word


def test_lines_set_one_a_line_stay_apart_and_wrapped_lines_stay_together():
    defs = ["Average denotes average of opening and closing balance",
            "EBITDA: Earnings before interest, tax, depreciation & amortisation",
            "PAT: Profit after tax",
            "Net Worth = Equity Share Capital + Other Equity, as reported in the balance sheet of the year"]
    words = [w for k, t in enumerate(defs) for w in line(t, 26, 100 + 12 * k, size=9)]
    got = texts(layout.analyse_page(page(words), set(), 9))
    assert got == defs
    # a paragraph's wrapped lines (each full: the next word wouldn't fit) and a line that goes on
    # in lower case stay one paragraph
    para = ["The Company continued to invest in brands and", "distribution, and its Revenue grew 12% over",
            "Last Year."]
    words = [w for k, t in enumerate(para) for w in line(t, 26, 100 + 12 * k, size=9)]
    assert texts(layout.analyse_page(page(words), set(), 9)) == [" ".join(para)]


def test_short_line_rule():
    # "Water Stewardship" | "Afforestation": the next word fits on the line above: a new line
    assert layout.short_line([150.0], 300.0, 60.0, "Afforestation", 10.0, "Water Stewardship")
    # the line above was full: a wrap
    assert not layout.short_line([295.0], 300.0, 60.0, "Afforestation", 10.0, "Water Stewardship")
    # lower case goes on; an unfinished line goes on
    assert not layout.short_line([150.0], 300.0, 40.0, "and growth", 10.0, "Water Stewardship")
    assert not layout.short_line([150.0], 300.0, 40.0, "Growth", 10.0, "Revenue,")


def _el(i, kind, bbox, text="x", size=12.0):
    return E.Element(i, kind, bbox, text=text, html=text, size=size)


def test_web_page_panels_side_by_side_are_read_panel_by_panel():
    a1, a2 = _el("a1", "text", (60, 100, 300, 115), "Left one"), _el("a2", "text", (60, 160, 300, 175), "Left two")
    b1, b2 = _el("b1", "text", (420, 92, 700, 107), "Right one"), _el("b2", "text", (420, 130, 700, 145), "Right two")
    got = E.panel_order([b1, a1, b2, a2], [(50, 90, 310, 190), (410, 85, 710, 150)])
    assert [e.id for e in got] == ["a1", "a2", "b1", "b2"]
    # a grid of tiles, each its own panel, reads row by row
    t = [_el(f"t{r}{c}", "text", (60 + 200 * c, 100 + 80 * r, 200 + 200 * c, 115 + 80 * r)) for r in range(2) for c in range(3)]
    v = [_el(f"v{r}{c}", "text", (60 + 200 * c, 120 + 80 * r, 200 + 200 * c, 135 + 80 * r)) for r in range(2) for c in range(3)]
    boxes = [(55 + 200 * c, 95 + 80 * r, 205 + 200 * c, 140 + 80 * r) for r in range(2) for c in range(3)]
    got = [e.id for e in E.panel_order(t + v, boxes)]
    assert got == ["t00", "v00", "t01", "v01", "t02", "v02", "t10", "v10", "t11", "v11", "t12", "v12"]


def test_web_block_lines_set_one_a_line_are_split():
    def ln(text, x, y, size=10.0):
        chars, cx = [], x
        for ch in text:
            chars.append({"c": ch, "bbox": (cx, y, cx + 0.5 * size, y + size)})
            cx += 0.5 * size
        return {"bbox": (x, y, cx, y + size), "spans": [{"text": text, "size": size, "chars": chars}]}
    items = ["Water Stewardship", "Afforestation", "Green Buildings", "Benchmarked Energy & Water Consumption"]
    blk = {"type": 0, "bbox": (0, 0, 0, 0), "lines": [ln(t, 40, 100 + 12 * k) for k, t in enumerate(items)]}
    parts = E._split_short(blk)
    assert [[E._line_text(x) for x in p["lines"]] for p in parts] == [[t] for t in items]
    wrapped = ["Robust growth in the packaging and", "paperboards businesses drove the segment"]
    blk = {"type": 0, "bbox": (0, 0, 0, 0), "lines": [ln(t, 40, 100 + 12 * k) for k, t in enumerate(wrapped)]}
    assert len(E._split_short(blk)) == 1


def test_the_ai_layout_never_reorders_the_page():
    els = [_el("t1", "text", (0, 0, 10, 10), "Title"), _el("t2", "text", (0, 20, 10, 30), "Foods"),
           _el("t3", "text", (40, 20, 50, 30), "Personal Care"), _el("t4", "text", (0, 40, 10, 50), "Note"),
           _el("t5", "text", (40, 60, 50, 70), "Later card")]
    secs = [{"type": "cards", "cards": [{"title": ["t3"], "body": [], "picture": None},
                                        {"title": ["t2"], "body": [], "picture": None},
                                        {"title": ["t5"], "body": [], "picture": None}]},
            {"type": "heading", "level": 1, "ids": ["t1"]},
            {"type": "paragraph", "ids": ["t4"]}]
    got = ai_layout.in_reading_order(secs, els)
    assert [s["type"] for s in got] == ["heading", "cards", "paragraph", "cards"]
    assert [c["title"] for c in got[1]["cards"]] == [["t2"], ["t3"]] and got[3]["cards"][0]["title"] == ["t5"]


def test_a_note_opened_by_the_pages_own_reference_mark_is_a_line_of_its_own():
    words = line("Net Worth Per Share *", 26, 60, size=9) + line("12.13", 300, 60, size=9) + \
        line("Figures for earlier years are restated as per the standard and", 26, 100, size=9) + \
        line("* To facilitate comparison", 26, 112, size=9) + \
        line("adjusted for the Bonus Issue in the year and", 26, 140, size=9) + \
        line("^^ Figures are restated", 26, 152, size=9)
    got = texts(layout.analyse_page(page(words), set(), 9))
    assert "* To facilitate comparison" in got
    # "^^" is set after nothing on the page: it is no reference mark there, so the line runs on
    assert "adjusted for the Bonus Issue in the year and ^^ Figures are restated" in got
    assert layout.opens_note(line("(ii) Cash flow hedges", 0, 0)) and layout.opens_note(line("3. Net Cash Flow", 0, 0))
    assert not layout.opens_note(line("& Personal Wash", 0, 0), {"*"})


def test_a_letter_a_symbol_font_draws_as_a_bullet_marks_its_points():
    def mark(x, y):
        return Word("z", (x, y, x + 7, y + 9), 1.0, 9.0, font="Dingbats", style=(False, False, 0x45559C))

    def text(t, x, y):
        return [Word(w.text, w.bbox, 1.0, 9.0, font="Body", style=(False, False, 0)) for w in line(t, x, y, size=9)]
    words = [mark(51, 100), *text("Create multiple drivers of growth", 63, 100),
             mark(51, 112), *text("Enhance the competitive power", 63, 112)]
    got = texts(layout.analyse_page(page(words), set(), 9))
    assert got == ["• Create multiple drivers of growth", "• Enhance the competitive power"]
    # one such letter alone is a letter
    assert layout.letter_marks(words[:6]) == words[:6]


def test_a_joining_mark_opening_a_wrapped_line_is_no_note():
    words = line("Revenue & Profit", 26, 40, size=9) + \
        line("Building a climate resilient business through Climate Action", 26, 100, size=9) + \
        line("& Sustainability", 26, 112, size=9)
    got = texts(layout.analyse_page(page(words), set(), 9))
    assert not any(t == "& Sustainability" for t in got)
    assert "&" not in layout.page_reference_marks(words)


def test_a_label_and_a_value_in_two_framed_cards_are_no_tile():
    # "renewable sources" ends the top card; "90%" opens the card under it (the cards overlap a
    # little, as the PDF draws them): two cards' words, never one KPI tile
    words = line("41.3%", 412, 40, size=40) + line("of ITC's energy is from", 412, 92) + \
        line("renewable sources", 412, 110) + line("12 ITC units met more than", 412, 148) + \
        line("90%", 412, 170, size=40) + line("of their electrical energy", 412, 225)
    els = layout.analyse_page(page(words, boxes=[(374, 11, 648, 148), (374, 134, 648, 292)]), set(), BODY)
    # the value's tile is its own card's: the label over it in that card, number and all
    stats = [e for e in els if isinstance(e, layout.StatEl)]
    assert [" ".join(w.text for w in s.label) for s in stats] == ["12 ITC units met more than"]
    assert "of ITC's energy is from renewable sources" in texts(els)


def test_a_label_touches_its_value_only_inside_their_card():
    # a page title set over two lines of one large type, the lines overlapping (Apple p8
    # "Apple" / "2030"): no card round them, so one block of type, never a KPI tile
    words = line("Apple", 26, 72, size=54) + line("2030", 26, 112, size=54) + \
        line("Our goal is to be carbon neutral across our footprint", 28, 495)
    els = layout.analyse_page(page(words), set(), BODY)
    assert not any(isinstance(e, layout.StatEl) for e in els)
    assert any(t.startswith("Apple") for t in texts(els))
    # a label set right on top of the large value under it, both in one drawn card (ESG p27):
    # one tile
    words = line("12 ITC units met more than", 412, 148) + line("90%", 412, 163, size=48)
    els = layout.analyse_page(page(words, boxes=[(374, 134, 648, 292)]), set(), BODY)
    assert [" ".join(w.text for w in s.label) for s in els if isinstance(s, layout.StatEl)] == ["12 ITC units met more than"]


def test_a_text_column_beside_stacked_panels_reads_column_then_panels():
    left = [w for k in range(8) for w in line(f"Column line {k} of running text here", 40, 100 + 20 * k)]
    p1 = line("Approach", 420, 110) + line("Identify the stakeholders", 420, 140)
    p2 = line("Governance", 420, 230) + line("Committee of the Board", 420, 260)
    title = line("Stakeholder Engagement across the whole page", 40, 50, size=24)
    els = layout.analyse_page(page(title + left + p1 + p2, boxes=[(400, 95, 700, 170), (400, 215, 700, 290)]), set(), BODY)
    got = [t.split()[0] for t in texts(els)]
    assert got == ["Stakeholder", "Column", "Approach", "Identify", "Governance", "Committee"]


def test_a_full_height_picture_beside_a_page_of_columns():
    # a spread: a photo page on the left; on the right a title across the page over two columns,
    # each of two paragraphs set at the same heights as the other column's
    words = line("A title across the whole right page", 520, 40, size=24)
    for col, x in (("Left", 520), ("Right", 740)):
        for para, y0 in ((0, 100), (1, 200)):
            for k in range(3):
                words += line(f"{col} para {para} line {k} and more", x, y0 + 20 * k)
    els = layout.analyse_page(page(words, images=[(10, 10, 480, 530)]), set(), BODY)
    got = [" ".join(layout._text(e).split()[:3]) if isinstance(e, layout.TextEl) else "pic" for e in els]
    assert got == ["pic", "A title across", "Left para 0", "Left para 1", "Right para 0", "Right para 1"]


def test_a_column_of_bare_marks_opens_the_lines_beside_it():
    def ln(text, x, y, size=10.0, colour=0):
        chars, cx = [], x
        for ch in text:
            chars.append({"c": ch, "bbox": (cx, y, cx + 0.5 * size, y + size)})
            cx += 0.5 * size
        return {"bbox": (x, y, cx, y + size), "spans": [{"text": text, "size": size, "color": colour, "chars": chars}]}
    marks = {"type": 0, "bbox": (53, 100, 58, 140), "lines": [ln("⁻", 53, 100), ln("⁻", 53, 130)]}
    text = {"type": 0, "bbox": (75, 100, 300, 150),
            "lines": [ln("Sustained investments over 4 decades", 75, 100), ln("3x scale-up in last 2 decades", 75, 130),
                      ln("fresh investments, de-bottlenecking", 75, 141)]}
    out = E._mark_columns([marks, text])
    assert [[E._line_text(x) for x in b["lines"]] for b in out] == \
        [["Sustained investments over 4 decades"], ["3x scale-up in last 2 decades", "fresh investments, de-bottlenecking"]]
    assert all(b.get("_bullet") for b in out)
    # a mark with no line beside it leaves the blocks as they are
    lone = {"type": 0, "bbox": (53, 300, 58, 310), "lines": [ln("⁻", 53, 300)]}
    assert E._mark_columns([lone, text]) == [lone, text]


def test_a_label_ending_in_a_colon_keeps_its_value():
    assert not layout.short_line([150.0], 400.0, 60.0, "Kolkata (West Bengal)", 10.0, "Headquarters:")
    words = line("Headquarters:", 26, 100, size=9) + line("Kolkata (West Bengal) and a long line of other words", 26, 112, size=9)
    assert texts(layout.analyse_page(page(words), set(), 9)) == ["Headquarters: Kolkata (West Bengal) and a long line of other words"]


def test_tiles_centred_on_one_row_read_left_to_right():
    # three value-over-label tiles of one row, the third set higher (its icon is taller)
    a = _el("a", "text", (118, 115, 278, 167), "69,446 cr. FY24 Gross Revenue", size=20)
    b = _el("b", "text", (443, 111, 567, 187), "24,479 cr. FY24 EBITDA Margins", size=20)
    c = _el("c", "text", (762, 100, 870, 176), "12 Future-ready Businesses", size=20)
    d = _el("d", "text", (113, 261, 304, 337), "25+ World-class Mother Brands", size=20)
    assert [e.id for e in E.reading_order([c, d, b, a])] == ["a", "b", "c", "d"]


def test_a_row_heading_over_one_picture_heads_the_whole_row():
    head = _el("h", "text", (426, 66, 476, 86), "FMCG", size=14)
    foods = _el("p9", "picture", (85, 121, 311, 240))
    care = _el("p6", "picture", (383, 98, 573, 237))
    edu = _el("p4", "picture", (594, 102, 836, 213))
    assert [e.id for e in E.reading_order([care, edu, head, foods])] == ["h", "p9", "p6", "p4"]


def test_an_auditors_block_beside_the_boards_signatures_reads_block_by_block():
    # the auditor's lines at one pitch on the left; the Board's names and titles at another on
    # the right (their lines a few points off the left block's rows)
    left = ["In terms of our report attached", "For S R B C & CO LLP", "Chartered Accountants",
            "Firm Registration Number: 324982E", "Arvind Sethi", "Partner", "Kolkata, May 21, 2026"]
    words = line("The accompanying notes 1 to 32 are an integral part of the Financial Statements.", 34, 706, size=8.5)
    for k, t in enumerate(left):
        words += line(t, 34, 719 + 10 * k, size=8.8)
    for name, title, y in (("S. PURI", "Chairman & Managing Director", 731), ("S. DUTTA", "Director & CFO", 752),
                           ("R. K. SINGHI", "Company Secretary", 773)):
        words += line(name, 341, y, size=8.8) + line(title, 440, y, size=8.8) + line("(DIN : 0028)", 341, y + 10, size=8.2)
    els = layout.analyse_page(page(words), set(), 8.8)
    got = [t.split()[0] for t in texts(els)]
    assert got[:9] == ["The", "In", "For", "Chartered", "Firm", "Arvind", "Partner", "Kolkata,", "S."]


def test_a_question_over_its_answer_over_a_picture_is_no_picture_title():
    words = line("Q2. What are the Core Values of ITC?", 58, 243, size=11, bold=True) + \
        line("ITC's core values are aimed at developing a customer focused organisation", 89, 264, size=11) + \
        line("which creates value for all its stakeholders", 89, 278, size=11)
    els = layout.analyse_page(page(words, images=[(89, 295, 537, 529)]), set(), 11)
    order = [layout._text(e).split()[0] if isinstance(e, layout.TextEl) else "pic" for e in els]
    assert order == ["Q2.", "ITC's", "pic"]


def test_a_backdrop_crossing_the_column_frames_frames_none_of_them():
    # three framed columns; a backdrop shape runs from the page's left edge across column 2's frame
    c1 = [_el("a1", "text", (30, 120, 150, 135), "Fabelle"), _el("a2", "text", (30, 300, 150, 315), "Dark Fantasy")]
    c2 = [_el("b1", "text", (370, 120, 600, 135), "Charmis"), _el("b2", "text", (370, 300, 600, 315), "Dermafique")]
    c3 = [_el("c1", "text", (690, 120, 930, 135), "Classmate"), _el("c2", "text", (690, 300, 930, 315), "Origami")]
    frames = [(8, 97, 342, 523), (353, 97, 663, 523), (671, 97, 952, 523), (0, 0, 399, 540)]
    got = [e.id for e in E.panel_order(c1 + c2 + c3, frames)]
    assert got == ["a1", "a2", "b1", "b2", "c1", "c2"]


def test_a_dash_opening_a_point_keeps_the_number_after_it():
    words = line("• Fresh Food Business continued its robust growth", 64, 576, size=10.6)
    for k, t in enumerate(["GMV grew 53% YoY; ARR crosses Rs. 320 cr.", "7 new kitchens opened during the quarter",
                           "Prasuma Chilli Chow launched"]):
        y = 605 + 16 * k
        words += [word("-", 81, y, size=10.6), *line(t, 99, y, size=10.6)]
    got = texts(layout.analyse_page(page(words), set(), 10.6))
    assert got[1:] == ["- GMV grew 53% YoY; ARR crosses Rs. 320 cr.", "- 7 new kitchens opened during the quarter",
                       "- Prasuma Chilli Chow launched"]


def _blk(i, page, bbox, text, lst=None, fn=False):
    b = {"id": i, "type": "paragraph", "runs": [{"t": text}], "source": {"page": page, "bbox": list(bbox)}}
    if lst is not None:
        b["list"] = lst
    if fn:
        b["footnote"] = True
    return b


def test_the_notes_at_a_pages_foot_stay_before_the_next_pages_words():
    # press release Q1 p1-p2: the PDF reads p1's bullet, p1's notes and footer, then p2's
    # "mitigated through …": p2's words never move ahead of p1's notes (they'd fall under p1's
    # anchor and p1's notes under p2's)
    from app.render import story
    blocks = [_blk("a", 1, (100, 716, 539, 741), "▪ Sharp cost increase, being proactively", 2),
              _blk("b", 1, (69, 783, 147, 792), "Standalone financials"),
              _blk("c", 1, (113, 798, 492, 808), "FMCG | PAPERBOARDS | AGRI-BUSINESS", fn=True),
              _blk("d", 2, (118, 53, 539, 76), "mitigated through focused cost management")]
    assert [b["id"] for b in story._join_across_pages(blocks)] == ["a", "b", "c", "d"]
    # with nothing set between, the sentence is still one paragraph across the break
    out = story._join_across_pages([blocks[0], blocks[3]])
    assert [b["id"] for b in out] == ["a"]
    assert "".join(r.get("t", "") for r in out[0]["runs"]).endswith("mitigated through focused cost management")


def test_a_list_broken_off_by_a_page_goes_on_with_the_next_pages_sub_points():
    from app.render import story
    prev = [_blk("p1", 1, (64, 625, 360, 639), "• FMCG Segment sustains growth", 0),
            _blk("p2", 1, (81, 654, 539, 678), "- Biscuits, Snacks", 1)]
    nxt = [_blk("q1", 2, (81, 52, 532, 63), "- Digital-first portfolio", 0),
           _blk("q2", 2, (64, 115, 538, 128), "• Cigarettes Business", 0)]
    at, moved = story._list_carried_over(prev, nxt, frozenset())
    assert at == 2 and [b["id"] for b in moved] == ["q1"] and moved[0]["list"] == 1
    assert moved[0]["runs"][0] == {"t": "", "pa": 2}


def test_a_list_broken_off_before_the_pages_notes_goes_on_after_them():
    # press release Q2 p1-p2: p1's list, p1's notes and footer, then p2's first points, as the
    # PDF reads them; each page's words under its own anchor
    from app.render import story
    p1 = [_blk("p1", 1, (64, 625, 360, 639), "• FMCG Segment sustains growth", 0),
          _blk("p2", 1, (81, 654, 539, 678), "- Biscuits, Snacks", 1),
          _blk("n1", 1, (63, 761, 111, 770), "1. Like to like"),
          _blk("f1", 1, (113, 798, 492, 808), "Visit us at the company's site", fn=True)]
    p2 = [_blk("q1", 2, (81, 52, 532, 63), "- Digital-first portfolio", 0),
          _blk("q2", 2, (64, 115, 538, 128), "• Cigarettes Business", 0)]
    assert story._list_carried_over(p1, p2, frozenset()) == (0, [])
    schema = {"sections": [{"id": "s1", "heading": [{"t": "Results"}], "blocks": p1},
                           {"id": "s2", "heading": [], "blocks": p2}]}
    order = story.document_order(schema, {})
    assert [b["id"] for b in order["s1"]] == ["p1", "p2", "n1", "f1"]
    assert [b["id"] for b in order["s2"]] == ["q1", "q2"]


def test_a_bold_line_under_other_text_in_its_card_is_no_heading():
    from app.render import web_layout
    e = _el("t5", "text", (71, 194, 257, 212), "Strong presence in North", size=12)
    e.bold = True
    assert web_layout.heading_level(e, 12) == 3
    e.meta["in_card"] = True
    assert web_layout.heading_level(e, 12) is None
