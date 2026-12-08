"""A drawn box and what belongs to it are read as one unit, in the PDF's order (round 10, "order wrong"):

  - a heading set right over a framed column (its name over the frame) is read with that column,
    first: name, its points, next name, its points — not all the names, then all the points
    (layout._heads_over / elements.panel_order); it is no caption of a picture over the row;
  - framed headings at the head of text columns don't stop the columns being read one by one
    (layout._extend runs a gutter on past a panel set in one column);
  - a picture set across two columns doesn't make them read row by row across both
    (layout._column_order loose);
  - on the web page: columns each under their own title become cards, each title over its own
    points (web_layout.columns), a box's title tab heads its card (panel_cards), a bar inside a
    larger card stays in it (nested_tiles), boxes with something else between them are no row,
    and no cut runs through a box (_panels_whole).

Pure-function tests on word boxes and web elements: no PDF, no database."""

from __future__ import annotations

from app.extraction import layout
from app.extraction.pdf import PageData, Word
from app.render import elements as E
from app.render import web_layout
from app.render.elements import Element

W, H = 960.0, 540.0
BODY = 12.0


def word(text, x, y, *, size=BODY, bold=False):
    return Word(text, (x, y, x + 0.5 * size * len(text), y + size), 1.0, size, bold)


def line(text, x, y, *, size=BODY, bold=False):
    out, cx = [], x
    for t in text.split():
        out.append(word(t, cx, y, size=size, bold=bold))
        cx += 0.5 * size * len(t) + 0.3 * size
    return out


def page(words, *, boxes=(), images=()):
    return PageData(1, W, H, "text_layer", words, "usable text layer", image_regions=list(images), boxes=list(boxes))


def texts(els):
    return [layout._text(e) for e in els if isinstance(e, layout.TextEl)]


# ------------------------------------------------------------------ extraction

def _framed_columns():
    words, boxes = [], []
    for k, (name, items) in enumerate([("Environment", ["Climate Resilience", "Water Security", "Afforestation"]),
                                       ("Social", ["Sustainable Livelihoods", "Empowering Farmers"]),
                                       ("Governance", ["Ethics & Integrity", "Code of Conduct", "Remuneration Policy"])]):
        x = 40 + 300 * k
        words += line(name, x + 60, 120, size=22, bold=True)
        boxes.append((x, 160, x + 260, 400))
        for i, it in enumerate(items):
            words += line("• " + it, x + 10, 180 + 30 * i)
    return words, boxes


def test_a_heading_over_a_frame_is_read_with_its_column():
    words, boxes = _framed_columns()
    got = texts(layout.analyse_page(page(words, boxes=boxes), set(), BODY))
    assert got.index("Environment") < got.index("• Climate Resilience") < got.index("• Afforestation") \
        < got.index("Social") < got.index("• Sustainable Livelihoods") < got.index("Governance") \
        < got.index("• Ethics & Integrity")


def test_without_frames_the_headings_stay_a_row():
    words, _ = _framed_columns()
    got = texts(layout.analyse_page(page(words), set(), BODY))
    assert got.index("Governance") < got.index("• Climate Resilience")


def test_a_heading_over_two_frames_heads_neither():
    words = line("Our pillars", 300, 120, size=22, bold=True)
    for k in range(2):
        x = 40 + 300 * k
        words += line(f"• Point {k} one", x + 10, 180) + line(f"• Point {k} two", x + 10, 210)
    boxes = [(40, 160, 300, 260), (340, 160, 600, 260)]
    got = texts(layout.analyse_page(page(words, boxes=boxes), set(), BODY))
    assert got[0] == "Our pillars"


def test_framed_headings_at_the_head_of_columns_keep_the_columns():
    words, boxes = [], []
    for k, name in enumerate(["Data Security", "Human Rights"]):
        x = 40 + 300 * k
        # a pill: its number and its name in one frame
        words += line(str(11 + k), x + 4, 100) + line(name, x + 30, 100, bold=True)
        boxes.append((x, 96, x + 200, 116))
        for i in range(6):
            words += line("robust security and privacy practice", x, 130 + 14 * i)
        words += line(name + " ends here now", x, 130 + 14 * 6)
    got = texts(layout.analyse_page(page(words, boxes=boxes), set(), BODY))

    def at(part):
        return next(k for k, t in enumerate(got) if part in t)
    assert at("Data Security ends here now") < at("Human Rights") < at("Human Rights ends here now")


def test_a_picture_across_two_columns_does_not_interleave_them():
    def te(text, x, y):
        return layout.TextEl("paragraph", [line(text, x, y)], BODY)
    left = [te(f"• Left point {i} on the left side of the page", 40, 100 + 30 * i) for i in range(4)]
    right = [te(f"• Right point {i} on the right side of the page", 340, 102 + 30 * i) for i in range(4)]
    lower_l = [te(f"• Left lower {i} on the left side of the page", 40, 260 + 30 * i) for i in range(3)]
    lower_r = [te(f"• Right lower {i} on the right side of the page", 340, 262 + 30 * i) for i in range(3)]
    pic = layout.ChartEl((250, 190, 380, 250), False, [], [])
    got = [layout._text(e) if isinstance(e, layout.TextEl) else "PIC"
           for e in layout._order(left + right + lower_l + lower_r + [pic])]
    upper_l = [k for k, t in enumerate(got) if t.startswith("• Left point")]
    upper_r = [k for k, t in enumerate(got) if t.startswith("• Right point")]
    lower_l = [k for k, t in enumerate(got) if t.startswith("• Left lower")]
    lower_r = [k for k, t in enumerate(got) if t.startswith("• Right lower")]
    assert max(upper_l) < min(upper_r) < max(upper_r) < min(lower_l) <= max(lower_l) < min(lower_r)
    assert "PIC" in got


# ------------------------------------------------------------------ web page

def _el(i, bbox, text, size=12.0, **meta):
    e = Element(i, "text", bbox, text=text, html=text, size=size, bold=size > 14)
    e.meta.update(meta)
    return e


def _titled_columns():
    els = []
    for k, (name, items) in enumerate([("Adds Scale", ["Immediate addition", "Scope for expansion"]),
                                       ("Locational Advantage", ["Facility in North India", "Efficient servicing"]),
                                       ("Value Unlock", ["Quality improvement", "Mix enrichment", "Operating leverage"])]):
        x = 40 + 300 * k
        # (each title on its own coloured shape, which runs on behind the box of points under it)
        els.append(_el(f"h{k}", (x + 20, 160 - 3 * k, x + 200, 178 - 3 * k), name, 18.0, panel_box=(x, 80, x + 218, 390)))
        for i, it in enumerate(items):
            els.append(_el(f"b{k}{i}", (x + 25, 230 + 30 * i, x + 210, 246 + 30 * i), it, bullet="#000000",
                           panel_box=(x, 214, x + 220, 400)))
    return els


def _cards(secs):
    return [s for s in secs if s["type"] == "cards"]


def test_columns_each_under_their_own_title_are_cards_with_their_titles():
    els = _titled_columns()
    secs, _ = web_layout.auto_layout(els)
    cards = [c for s in _cards(secs) for c in s["cards"]]
    by_title = {tuple(c["title"]): c["body"] for c in cards}
    assert by_title[("h0",)] == ["b00", "b01"]
    assert by_title[("h1",)] == ["b10", "b11"]
    assert by_title[("h2",)] == ["b20", "b21", "b22"]
    # no heading section of the titles above all the points
    assert not any(s["type"] == "heading" for s in secs)


def test_a_bar_inside_a_larger_card_stays_in_that_card():
    box = (40, 100, 200, 300)
    els = [_el("t1", (50, 110, 120, 122), "On track", panel_box=box),
           _el("t2", (100, 130, 190, 146), "Target 60%", panel_box=box),
           _el("t3", (55, 200, 80, 210), "2030", panel_box=box, tile=(1, "#d9bbc6", "title")),
           _el("t4", (50, 215, 95, 225), "Baseline Year", panel_box=box, tile=(1, "#d9bbc6", "body")),
           _el("u1", (260, 200, 300, 210), "2035", tile=(2, "#d9bbc6", "title")),
           _el("u2", (255, 215, 320, 225), "Baseline Year", tile=(2, "#d9bbc6", "body"))]
    assert web_layout.nested_tiles(els) == {1}


def test_a_title_tab_over_a_box_heads_its_card():
    els = []
    for k in range(2):
        x = 40 + 200 * k
        box = (x, 160, x + 160, 300)
        els.append(_el(f"tab{k}", (x + 10, 120, x + 150, 150), f"Reduce water use by half {k}",
                       bg="#9c416f", bg_box=(x, 110, x + 160, 160)))
        els.append(_el(f"s{k}", (x + 10, 165, x + 50, 175), "Achieved", panel_box=box))
        els.append(_el(f"v{k}", (x + 60, 190, x + 150, 210), "Target 40%", panel_box=box))
    out = web_layout.panel_cards([{"type": "paragraph", "ids": [e.id for e in els]}], els)
    cards = _cards(out)[0]["cards"]
    assert [c["title"] for c in cards] == [["tab0"], ["tab1"]]
    assert cards[0]["body"] == ["s0", "v0"]


def test_boxes_with_something_between_them_are_no_row():
    els = []
    for k, x in enumerate((40, 600)):
        box = (x, 160, x + 160, 300)
        els += [_el(f"a{k}", (x + 10, 170, x + 150, 185), f"Card {k} name", panel_box=box),
                _el(f"b{k}", (x + 10, 200, x + 150, 215), f"Card {k} text", panel_box=box)]
    fold = Element("p1", "picture", (300, 0, 340, 540))
    out = web_layout.panel_cards([{"type": "paragraph", "ids": [e.id for e in els]}], els + [fold])
    assert not _cards(out)
    out = web_layout.panel_cards([{"type": "paragraph", "ids": [e.id for e in els]}], els)
    assert len(_cards(out)[0]["cards"]) == 2


def test_no_cut_runs_through_a_box():
    box = (40, 100, 400, 300)
    a = _el("a", (50, 110, 390, 125), "Card name set across the box", panel_box=box)
    b = _el("b", (50, 250, 150, 265), "left half", panel_box=box)
    c = _el("c", (250, 250, 390, 265), "right half", panel_box=box)
    d = _el("d", (500, 110, 700, 125), "Text beside the box")
    groups = web_layout._spans([a, b, c, d], 1, web_layout.ROW_GAP)
    assert any({"a", "b", "c"} <= {e.id for e in g} for g in groups)
    # inside the box (all that is left), its own pieces part as before
    assert len(web_layout._spans([a, b, c], 1, web_layout.ROW_GAP)) == 2


def test_web_heading_over_a_frame_reads_with_it():
    names = [_el(f"n{k}", (60 + 300 * k, 100, 200 + 300 * k, 120), f"Name {k}", 18.0) for k in range(2)]
    items = [_el(f"i{k}{i}", (50 + 300 * k, 150 + 30 * i, 250 + 300 * k, 165 + 30 * i), f"Point {k}{i}")
             for k in range(2) for i in range(2)]
    frames = [(40 + 300 * k, 130, 260 + 300 * k, 220) for k in range(2)]
    got = [e.id for e in E.panel_order(names + items, frames)]
    assert got == ["n0", "i00", "i01", "n1", "i10", "i11"]


def test_a_title_tab_over_a_text_box_is_no_caption_of_the_picture_above():
    pic = (40, 40, 210, 140)
    tab = _el("t1", (50, 150, 190, 170), "Reduce water use", bg="#9c416f", bg_box=(40, 145, 200, 176))
    inside = _el("t2", (50, 178, 120, 190), "Achieved", panel_box=(40, 176, 200, 300))
    caps = E._captions_under([pic], [tab, inside], [], set())
    assert caps == {}
    # the same line on a bar with nothing under it is the picture's caption
    alone = _el("t3", (50, 150, 190, 170), "Climate Change", bg="#9c416f", bg_box=(40, 145, 200, 176))
    assert E._captions_under([pic], [alone], [], set()) == {0: [alone]}


def test_two_signatories_set_flush_right_side_by_side_are_read_one_by_one():
    def right_line(text, x1, y, size=9.0):
        ws = text.split()
        w = sum(0.5 * size * len(t) for t in ws) + 0.3 * size * (len(ws) - 1)
        return line(text, x1 - w, y, size=size)
    words = line("The Board approved the results at its meeting held today in the city", 40, 300, size=9.0)
    for x1 in (314, 570):
        words += right_line("Sd/-", x1, 427)
        words += right_line("Director & Chief Financial Officer" if x1 == 314 else "Chairman & Managing Director", x1, 437)
        words += right_line("(DIN : 00280529)" if x1 == 314 else "(DIN : 01804345)", x1, 447)
    words += line("Dated : July 2026", 30, 437, size=9.0)
    got = texts(layout.analyse_page(page(words), set(), 9.0))

    def at(part):
        return next(k for k, t in enumerate(got) if part in t)
    assert at("Officer") < at("00280529") < at("Chairman") < at("01804345")


def test_a_dash_between_words_of_a_sentence_is_no_table_cell():
    # (justified: word spaces of 5 points, as the statement sets them)
    ws, x = [], 34.0
    for t in "that are within the scope of Ind AS 116 – Leases, if any".split():
        ws.append(word(t, x, 558, size=9.2))
        x = ws[-1].bbox[2] + 5.0
    segs = layout.split_segments(ws, 30.0)
    assert len(segs) == 1
    # a nil dash between two values is still a cell of its own
    ws = [word("Revenue", 34, 558, size=9.2), word("116", 120, 558, size=9.2), word("–", 160, 558, size=9.2),
          word("240", 200, 558, size=9.2)]
    assert len(layout.split_segments(ws, 30.0)) == 4


def test_a_sentence_carried_across_two_columns_reads_band_by_band():
    def para(lines, x, y):
        return layout.TextEl("paragraph", [line(t, x, y + 12 * i, size=9.0) for i, t in enumerate(lines)], 9.0)
    a = para(["ITC Limited is a public limited company listed on", "the stock exchanges. The Company is a diversified"], 34, 138)
    b = para(["conglomerate with businesses spanning FMCG and", "Hotels, Paper and Packaging and Agri Business."], 303, 138)
    c = para(["Statement of Compliance applies to these financial", "statements prepared under the Act in full."], 34, 254)
    d = para(["Operating Cycle: all assets and liabilities are", "classified as current or non-current here."], 303, 254)
    e = para(["The financial statements are prepared in accordance", "with the historical cost convention here."], 34, 300)
    f = para(["Property, plant and equipment are stated at cost", "less accumulated depreciation and losses."], 303, 300)
    # (the columns parted by a rule drawn down the page between them)
    rule = [(289.0, 130.0, 289.5, 340.0)]
    got = [layout._text(x)[:12] for x in layout._order([a, b, c, d, e, f], rule)]
    assert got.index("conglomerate") < got.index("Statement of") < got.index("The financia") < got.index("Operating Cy")
    # a left column ending its sentence reads down the whole column first, as before
    a2 = para(["ITC Limited is a public limited company listed on", "the stock exchanges of the country today."], 34, 138)
    b2 = para(["Conglomerate with businesses spanning FMCG and", "Hotels, Paper and Packaging and Agri Business."], 303, 138)
    got = [layout._text(x)[:12] for x in layout._order([a2, b2, c, d, e, f], rule)]
    assert got.index("The financia") < got.index("Conglomerate")


def _blk(i, page, bbox, text, lst=None, fn=False):
    b = {"id": i, "type": "paragraph", "runs": [{"t": text}], "source": {"page": page, "bbox": list(bbox)}}
    if lst is not None:
        b["list"] = lst
    if fn:
        b["footnote"] = True
    return b


def test_points_after_the_previous_pages_notes_stay_there_nested_at_their_level():
    from app.render import story
    p1 = [_blk("a", 1, (64, 600, 540, 620), "• FMCG Segment sustains growth", 0),
          _blk("b", 1, (81, 625, 540, 640), "- Seg. EBITDA margin expands", 1),
          _blk("n1", 1, (63, 761, 110, 770), "1. Like to like"),
          _blk("f", 1, (112, 798, 490, 808), "Visit us at the website", fn=True)]
    p2 = [_blk("d", 2, (81, 52, 540, 66), "- Digital-first portfolio sustains high growth", 0),
          _blk("e", 2, (81, 69, 540, 82), "- NewGen channels witness robust growth", 0),
          _blk("g", 2, (64, 115, 540, 130), "• Cigarettes Business remains resilient", 0)]
    schema = {"sections": [{"id": "s1", "heading": "Performance", "blocks": p1}, {"id": "s2", "blocks": p2}]}
    out = story.document_order(schema, {})
    # the PDF's order: page 1's list, its notes and footer, then page 2's points
    assert [b["id"] for b in out["s1"]] == ["a", "b", "n1", "f"]
    s2 = out["s2"]
    assert [b["id"] for b in s2] == ["d", "e", "g"]
    assert [b["list"] for b in s2] == [1, 1, 0]
    html = "".join(b.get("list_open", "") + "<li>" + b["id"] + b.get("list_close", "") for b in s2)
    assert html == '<ul class="doc-list"><li class="doc-list-on"><ul><li>d</li><li>e</li></ul></li><li>g</li></ul>'


def test_points_after_a_carried_sentence_go_on_with_the_list():
    from app.render import story
    p1 = [_blk("a", 1, (64, 600, 540, 620), "• FMCG delivers robust performance", 0),
          _blk("b", 1, (85, 625, 540, 640), "- Segment EBITDA margin up", 1),
          _blk("n1", 1, (69, 783, 200, 792), "Standalone financials."),
          _blk("f", 1, (112, 798, 490, 808), "Visit us at the website", fn=True)]
    p2 = [_blk("c", 2, (118, 53, 540, 66), "mitigated through focused cost management"),
          _blk("d", 2, (85, 81, 540, 95), "- Robust momentum continues in Digital-first", 0)]
    schema = {"sections": [{"id": "s1", "heading": "Performance", "blocks": p1}, {"id": "s2", "blocks": p2}]}
    out = story.document_order(schema, {})
    s2 = out["s2"]
    # (the sentence's rest goes back to the point it breaks off, past the notes and footer:
    # story._fragment_home; the points after it keep their list level)
    assert [b["id"] for b in s2] == ["d"] and s2[0]["list"] == 1
    assert "".join(r.get("t", "") for r in out["s1"][1]["runs"]).endswith("margin up mitigated through focused cost management")


def test_a_title_tab_reaching_over_the_boxs_top_still_heads_it():
    box = (45, 706, 280, 801)
    tab = _el("t27", (131, 690, 194, 712), "IMPACT", bg="#66a145", bg_box=(45, 689, 280, 711))
    body = [_el("t29", (74, 718, 253, 759), "Initial estimates indicate increase", panel_box=box),
            _el("t30", (61, 752, 264, 793), "15-20% increasing net returns", panel_box=box)]
    assert web_layout._head_over(box, body, [tab] + body, {box: body}) is tab


def test_points_of_two_panels_side_by_side_are_two_lists():
    from app.render import story
    bl = [_blk("a", 4, (52, 378, 336, 395), "▪ Global GDP growth remains below trend", 0),
          _blk("b", 4, (72, 448, 499, 484), "- Heightened uncertainty", 1),
          _blk("c", 4, (52, 492, 372, 509), "▪ Geopolitical & Climate risks", 0),
          _blk("d", 4, (573, 412, 855, 429), "▪ Real GDP growth expected at 6.4%", 0),
          _blk("e", 4, (573, 439, 905, 475), "▪ Key monitorable: West Asia", 0)]
    out = story.nest_lists(bl)
    opens = [b["list_open"] for b in out]
    assert opens[0].startswith('<ul class="doc-list">') and opens[3].startswith('<ul class="doc-list">')
    assert out[2]["list_close"].endswith("</ul>") and out[4]["list_close"].endswith("</ul>")


def test_lines_led_by_a_larger_figure_are_one_stat_a_line():
    def ln(fig, words, y, x=62.0):
        spans = []
        if fig:
            spans.append({"text": fig, "size": 14.0, "flags": 16, "chars": []})
        spans.append({"text": words, "size": 9.0, "flags": 0, "chars": []})
        return {"bbox": (x, y, x + 110, y + 14), "spans": spans}
    lines = [ln("400+", " scientists", 247), ln("900+", " patents", 268), ln("55", " labs", 289),
             ln("16", " pilot plants for", 310), ln("", "product development", 331)]
    b = {"lines": lines, "bbox": (62, 247, 185, 345)}
    parts = E._split_short(b)
    assert [len(p["lines"]) for p in parts] == [1, 1, 1, 2]
    # a paragraph whose lines open with plain words stays one block
    plain = {"lines": [ln("", "The Company has", 247), ln("", "invested in", 268), ln("", "research and", 289)],
             "bbox": (62, 247, 185, 300)}
    assert len(E._split_short(plain)) == 1


def test_notes_opened_by_a_hanging_mark_are_one_paragraph_each():
    def note(mark, first, rest, y):
        ws = [word(mark, 65, y, size=8.5)] + line(first, 76, y, size=8.5)
        return ws + line(rest, 76, y + 11, size=8.5)
    words = note("#", "Additional Tier 1 bonds which are perpetual in nature are issued by banks",
                 "These have been classified as debt instruments by the Company here", 613) \
        + note("*", "Investments in Fixed Maturity Plans that are intended to be held to maturity",
               "cost. The underlying instruments in the portfolio of these plans have minimal", 639) \
        + note("**", "Exchange Traded Target Maturity Index Funds follow a passive buy and hold",
               "except for meeting redemption and rebalancing requirements of the fund", 663)
    got = texts(layout.analyse_page(page(words), set(), 8.5))
    assert [t[:2] for t in got] == ["# ", "* ", "**"]


def test_a_line_of_several_texts_over_a_frame_heads_nothing():
    # a statement's title and its unit note on one line over the table's header frame
    words = line("B. Other Equity (Contd.)", 70, 81, size=9.0) + line("(₹ in Crores)", 738, 81, size=9.0) \
        + line("Reserves and Surplus", 347, 97, size=9.0) + line("Items of Other Comprehensive Income", 588, 97, size=9.0) \
        + line("Retained Earnings and other reserves of the company", 80, 130, size=9.0)
    got = texts(layout.analyse_page(page(words, boxes=[(69, 95, 788, 161)]), set(), 9.0))
    assert got.index("B. Other Equity (Contd.)") < got.index("Reserves and Surplus")
    # a row of captions over a page-wide footer bar heads nothing either
    caps = [_el(f"c{k}", (60 + 200 * k, 505, 160 + 200 * k, 515), f"Brand {k}") for k in range(3)]
    foot = [_el("n", (900, 525, 950, 535), "Page 19")]
    got = [e.id for e in E.panel_order(caps + foot + [_el("m", (20, 525, 80, 535), "Footer note")], [(0, 522, 960, 540)])]
    assert got[:3] == ["c0", "c1", "c2"]


def test_a_diagram_with_its_words_on_it_and_a_photo_column_beside_it_are_two_figures():
    diagram = Element("d", "picture", (400, 84, 701, 503), meta={"labels": [_el("l", (420, 400, 480, 420), "Pilot Plants")]})
    photos = Element("p", "picture", (730, 96, 951, 515))
    assert web_layout._apart([diagram, photos])
    # pictures set edge to edge (a logo against its worded name) and a small worded box at the end
    # of a wider picture's arrow stay one picture
    logo = Element("g", "picture", (370, 23, 427, 89))
    name = Element("n", "picture", (430, 23, 587, 92), meta={"labels": [_el("m", (440, 40, 580, 60), "ITC Limited")]})
    tier = Element("t", "picture", (305, 76, 507, 202))
    value = Element("v", "picture", (525, 127, 643, 182), meta={"labels": [_el("x", (540, 140, 630, 170), ">4500 cr.")]})
    assert not web_layout._apart([logo, name]) and not web_layout._apart([tier, value])


def test_a_line_over_the_pages_running_bar_is_not_its_title():
    photo = Element("p", "picture", (0, 66, 960, 523), meta={"backdrop": True})
    label = _el("a", (180, 200, 300, 240), "Specialised Research Platforms")
    line = _el("b", (350, 485, 613, 501), "Ranked Top Innovator in India^", size=16.0)
    bar = (0, 522, 960, 540)
    note = _el("c", (512, 526, 892, 538), "^amongst peers (source)", panel_box=bar)
    mark = _el("d", (7, 524, 102, 537), "Investor Day", panel_box=bar, furniture=True)
    num = _el("e", (920, 525, 954, 539), "27", panel_box=bar, furniture=True)
    secs, drawn = web_layout.auto_layout([photo, label, line, note, mark, num])
    ids = [i for s in secs for i in web_layout._section_ids(s)]
    assert ids.index("c") > ids.index("b") and line.meta.get("head_of") is None
