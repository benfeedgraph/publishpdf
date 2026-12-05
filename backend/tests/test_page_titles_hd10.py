"""Round 10 heading rules: a title set over two lines on a picture, in large type with tight
leading, is one title; a graphic's cut-out never spans the page's running text (no words shown
twice, as a picture and as text); a running logo is no part of a graphic."""
from __future__ import annotations

from app.extraction import layout
from app.extraction.page_titles import title_on_picture
from app.extraction.pdf import Word
from app.render import site


def _words(text: str, x: float, y: float, size: float, h: float | None = None) -> list[Word]:
    out = []
    for t in text.split():
        w = 0.55 * size * len(t)
        out.append(Word(t, (x, y, x + w, y + (h or size)), 1.0, size))
        x += w + 0.3 * size
    return out


def test_a_title_on_a_picture_set_in_tight_leading_is_one_title():
    # "Shaping" / "the future" at 46 pt: each line's box is 52 pt tall, so the second starts 2 pt
    # above the first one's foot
    first = _words("Shaping", 51, 154, 46, h=52)
    second = _words("the future", 51, 204, 46, h=52)
    pic = layout.ChartEl((0, 0, 600, 615), False, [], first + second)
    got = title_on_picture([pic], 9.0, 842)
    assert got and " ".join(w.text for w in got) == "Shaping the future"


def test_lines_a_line_apart_or_in_other_type_stay_apart():
    first = _words("Shaping", 51, 154, 46, h=52)
    far = _words("the future", 51, 270, 46, h=52)                 # more than a line under it
    pic = layout.ChartEl((0, 0, 600, 615), False, [], first + far)
    assert " ".join(w.text for w in title_on_picture([pic], 9.0, 842)) == "Shaping"
    small = _words("the future", 51, 204, 20)                      # other type
    pic = layout.ChartEl((0, 0, 600, 615), False, [], first + small)
    assert " ".join(w.text for w in title_on_picture([pic], 9.0, 842)) == "Shaping"


def _block(bid: str, kind: str, box, text: str = "") -> dict:
    b = {"id": bid, "type": kind, "source": {"page": 1, "bbox": list(box)}}
    if kind == "paragraph":
        b["runs"] = [{"t": text}]
    return b


def _section(sid: str, heading: str, box, blocks: list) -> dict:
    return {"id": sid, "heading": [{"t": heading}], "heading_text": heading, "source": {"page": 1, "bbox": list(box)},
            "blocks": blocks}


def test_a_graphic_is_cut_where_the_page_running_text_crosses_it():
    # a panel of labels (top), then a section heading and a paragraph of running text, then a
    # second panel with a photo whose rotated caption the reader put before that paragraph
    panel = [_block(f"a{i}", "paragraph", (66, 274 + 30 * i, 220, 300 + 30 * i), "label words") for i in range(5)]
    para = _block("p", "paragraph", (41, 485, 522, 526), "One of the core strengths lies in its robust network")
    caption = _block("c", "paragraph", (49, 619, 60, 749), "Indicative image")
    photo = _block("ph", "chart", (62, 540, 274, 752))
    tiles = [_block(f"t{i}", "paragraph", (302, 621 + 30 * i, 380, 640 + 30 * i), "General Trade") for i in range(3)]
    s1 = _section("s1", "250+ factories including", (66, 258, 204, 290), panel + [para, caption])
    s2 = _section("s2", "Smart Distribution Network", (41, 455, 488, 491), [photo] + tiles)
    bl = s1["blocks"] + s2["blocks"]
    members = panel + [caption, photo] + tiles
    box = [49, 274, 380, 752]
    parts = site.graphic_parts(members, box, bl, [s1, s2])
    assert len(parts) == 2
    (b1, ids1), (b2, ids2) = parts
    assert b1[1] == 258 and b1[3] == 420 and set(ids1) == {f"a{i}" for i in range(5)}
    # drawn at the photo, after the heading over it, not at the caption read before that heading
    assert ids2[0] == "ph" and set(ids2) == {"c", "ph", "t0", "t1", "t2"}
    assert b1[0] == b2[0] == 49 and b1[2] == b2[2] == 380


def test_a_graphic_with_no_running_text_across_it_stays_one_cut_out():
    labels = [_block(f"a{i}", "paragraph", (66, 274 + 60 * i, 220, 300 + 60 * i), "label words") for i in range(4)]
    pic = _block("ph", "chart", (300, 270, 500, 500))
    # a heading alone between two rows of a diagram's labels does not cut it
    s1 = _section("s1", "Inputs", (66, 302, 200, 330), labels + [pic])
    box = [66, 270, 500, 500]
    parts = site.graphic_parts(labels + [pic], box, s1["blocks"], [s1])
    assert len(parts) == 1 and parts[0][0] == tuple(box)


def test_a_running_logo_in_the_page_margin_is_furniture_not_a_photo_repeated_under_text():
    pages = {}
    for pg in range(1, 5):
        logo = {"id": f"l{pg}", "type": "chart", "source": {"page": pg, "bbox": [463, 0, 595, 81]}}
        full = {"id": f"f{pg}", "type": "chart", "source": {"page": pg, "bbox": [0, 0, 595, 842]}}
        text = {"id": f"t{pg}", "type": "paragraph", "runs": [{"t": "x"}], "source": {"page": pg, "bbox": [40, 120, 540, 200]}}
        pages[pg] = [logo, full, text] if pg > 1 else [logo, text]
    got = site.running_pictures(pages)
    # in the page's top margin (nothing else starts above its foot; a backdrop under it is behind it)
    assert got == {"l1", "l2", "l3", "l4"}
    # a full-page photo set in the same box on several pages has text over it: never furniture
    pages[2][2]["source"]["bbox"] = [40, 40, 540, 200]          # text beside the logo, in its band
    assert site.running_pictures(pages) == {"l1", "l3", "l4"}
    # on fewer pages than a running title needs: not furniture
    assert site.running_pictures({1: pages[1], 2: [pages[2][0], pages[2][2]]}) == set()


def test_under_the_covers_own_title_the_hero_shows_no_period_or_kind_the_cover_does_not_print():
    secs = [{"id": "s1", "heading": [{"t": "Proposed Demerger of Hotels Business"}], "page_title": True,
             "heading_text": "Proposed Demerger of Hotels Business", "source": {"page": 1}, "blocks": []}]
    meta = {"company": "ITC", "period_label": "Q2 FY2024", "report_type": "investor_presentation"}
    # the cover prints "Investor Presentation, 24th July, 2023": "Q2 FY2024" is not on it
    got = site._cover_title(secs, {"n": 1}, meta, printed="proposed demerger of hotels business investor presentation 24th july 2023")
    assert got and got["kind_shown"] is False
    # a cover that prints the period and kind shows them under its title, as before
    got = site._cover_title(secs, {"n": 1}, meta, printed="proposed demerger of hotels business q2 fy2024 investor presentation")
    assert got and got["kind_shown"] is True
    assert site._cover_title(secs, {"n": 1}, meta)["kind_shown"] is True          # no PDF: as before


def test_the_hero_names_the_report_by_its_entered_period_and_kind_only_where_page_one_prints_them():
    meta = {"company": "ITC Limited", "period_label": "Q1 FY27", "report_type": "quarterly_results"}
    # a press release: "Financial Results for the Quarter ended 30th June, 2026" — no "Q1 FY27"
    assert site.label_printed(meta, "itc limited media statement financial results for the quarter ended 30th june 2026") is False
    assert site.label_printed(meta, "itc limited q1 fy27 results") is True
    assert site.label_printed(meta, None) is True                                  # no PDF: as before


def _head(sid: str, text: str, box, blocks: list, **kw) -> dict:
    return {"id": sid, "heading": [{"t": text, "b": True}], "heading_text": text, "source": {"page": 22, "bbox": list(box)},
            "blocks": blocks, **kw}


def _para(bid: str, box, runs) -> dict:
    return {"id": bid, "type": "paragraph", "runs": runs, "source": {"page": 22, "bbox": list(box)}}


def test_a_card_title_read_around_its_badge_number_is_one_heading():
    from app.extraction.schema_builder import _join_badge_split_titles
    badge = _para("b1", (262, 148, 272, 166), [{"f": "p22f1", "b": True}])
    text = _para("b2", (109, 202, 171, 211), [{"t": "Risk Description"}])
    secs = [_head("s1", "Innovation and Consumer / Brand", (109, 145, 224, 177), [badge]),
            _head("s2", "Preference", (109, 177, 179, 193), [text])]
    figures = {"p22f1": {"section_id": "s1"}}
    got = _join_badge_split_titles(secs, {"s1": 14.0, "s2": 14.0}, figures)
    assert [s["heading_text"] for s in got] == ["Innovation and Consumer / Brand Preference"]
    assert [b["id"] for b in got[0]["blocks"]] == ["b1", "b2"]


def test_headings_with_no_badge_between_them_or_set_apart_stay_apart():
    from app.extraction.schema_builder import _join_badge_split_titles
    text = _para("b2", (109, 202, 171, 211), [{"t": "Risk Description"}])
    lone = _para("b3", (109, 180, 200, 190), [{"t": "Some words"}])          # words, not a badge
    secs = [_head("s1", "Innovation and Consumer / Brand", (109, 145, 224, 177), [lone]),
            _head("s2", "Preference", (109, 177, 179, 193), [text])]
    assert len(_join_badge_split_titles(secs, {"s1": 14.0, "s2": 14.0}, {})) == 2
    badge = _para("b1", (262, 148, 272, 166), [{"f": "p22f1"}])
    far = [_head("s1", "Talent Management", (716, 145, 798, 177), [badge]),
           _head("s2", "Corporate Reputation", (716, 260, 840, 276), [text])]    # further down: the next card
    assert len(_join_badge_split_titles(far, {"s1": 14.0, "s2": 14.0}, {})) == 2
    other = [_head("s1", "Talent Management", (716, 145, 798, 177), [badge]),
             _head("s2", "Corporate Reputation", (716, 178, 840, 190), [text])]  # other type
    assert len(_join_badge_split_titles(other, {"s1": 14.0, "s2": 9.0}, {})) == 2


def test_a_side_tab_set_up_the_page_is_never_the_title_of_the_table_beside_it():
    from app.render import story
    tab = {"id": "b1", "type": "paragraph", "runs": [{"t": "ITC Limited"}], "source": {"page": 3, "bbox": [12, 62, 28, 120]}}
    cap = {"id": "b2", "type": "paragraph", "runs": [{"t": "B. Other Equity"}], "source": {"page": 3, "bbox": [40, 130, 140, 142]}}
    table = {"id": "t1", "type": "table", "source": {"page": 3, "bbox": [40, 150, 560, 400]}}
    schema = {"sections": [{"id": "s1", "blocks": [tab, dict(table, id="t0"), cap, table]}]}
    assert story.heading_like(schema) == {"b2"}


def test_a_title_printed_on_the_bar_picture_beats_the_smaller_text_tagline_beside_it():
    from app.extraction.page_titles import picture_title_beside
    bar = _words("Consistently Strong Cash Flow Generation", 16, 18, 24)
    pic = layout.ChartEl((1, 6, 449, 59), False, [], bar)
    tag_words = _words("Strong Zero debt Balance Sheet", 620, 21, 20.1)
    tag = layout.TextEl("heading", [tag_words], 20.1)
    got = picture_title_beside([pic, tag], 15.96, 540, tag)
    assert got and " ".join(w.text for w in got) == "Consistently Strong Cash Flow Generation"
    # a phrase on a picture set no larger than the text title, or under it, is not the title
    small = layout.ChartEl((1, 6, 449, 59), False, [], _words("Consistently Strong Cash Flow", 16, 18, 20))
    assert picture_title_beside([small, tag], 15.96, 540, tag) is None
    under = layout.ChartEl((600, 60, 900, 120), False, [], _words("Consistently Strong Cash", 620, 70, 24))
    assert picture_title_beside([under, tag], 15.96, 540, tag) is None


def _tline(kind: str, text: str, x: float, y: float, size: float, bold: bool) -> layout.TextEl:
    ws, cx = [], x
    for t in text.split():
        w = 0.55 * size * len(t)
        ws.append(Word(t, (cx, y, cx + w, y + size), 1.0, size, bold))
        cx += w + 0.3 * size
    return layout.TextEl(kind, [ws], size)


def test_a_line_stopping_mid_phrase_over_the_title_starts_it_in_another_weight_too():
    from app.extraction.page_titles import title_lead
    lead = _tline("paragraph", "Announcing Strategic Acquisition of", 54, 267, 24, False)
    title = _tline("heading", "Mother Sparsh Baby Care Pvt. Ltd.", 58, 305, 24, True)
    assert title_lead([lead, title], title) == [lead]
    # a line in another weight that ends as a phrase does is not the title's first line
    kicker = _tline("paragraph", "Investor Presentation 2026", 54, 267, 24, False)
    assert title_lead([kicker, title], title) == []


def _painted_page(later_text: bool = True, opacity: float = 1.0, colour=(1, 1, 1)):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((84, 105), "DIY & Influencer led", fontsize=20, color=colour)
    page.draw_rect(pymupdf.Rect(10, 88, 313, 133), color=None, fill=(0.85, 0.9, 0.95), fill_opacity=opacity)
    if later_text:
        page.insert_text((60, 118), "DIY and Influencer led", fontsize=24, color=(0, 0.13, 0.38))
    page.insert_text((60, 300), "Some running text of the slide", fontsize=14)
    return doc, page


def test_text_painted_out_and_set_anew_in_its_place_is_read_once():
    from app.extraction.pdf import text_layer_words
    doc, page = _painted_page()
    words, _t, _b = text_layer_words(page)
    text = " ".join(w.text for w in words)
    assert "DIY and Influencer led" in text and "&" not in text and text.count("Influencer") == 1
    assert "Some running text" in text


def test_text_under_a_see_through_shape_or_with_nothing_set_over_it_stays():
    from app.extraction.pdf import painted_over, text_layer_words
    # the painted-out rule takes neither: a see-through shape hides nothing, and a shape with
    # nothing set in its place hides it for some other reason
    for kw in ({"opacity": 0.5}, {"later_text": False}):
        doc, page = _painted_page(**kw)
        assert painted_over(page) == [], kw
    # words a reader sees through a see-through shape stay words of the page (the white words on
    # white paper above show nothing with or without the shape: the unseen-text rule,
    # extraction.pdf.unseen_origins, leaves those out, as it does words an opaque shape covers)
    doc, page = _painted_page(opacity=0.5, colour=(0, 0.13, 0.38))
    words, _t, _b = text_layer_words(page)
    assert "&" in " ".join(w.text for w in words)


def test_the_web_page_lays_over_only_the_text_on_top():
    from app.render import pages
    doc, page = _painted_page()
    texts = " ".join(p.text for p in pages.page_pieces(page, {"figures": {}}, 1))
    assert "DIY and Influencer led" in texts and "&" not in texts


def _repainted_chart_page():
    """A chart pasted over an older one: its title and years hidden under an opaque box, the new
    title set in the same type, colour and place, the years again a few points across."""
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((30, 125), "Segment EBIT", fontsize=13.5)
    page.insert_text((66, 299), "2009", fontsize=13.5)
    page.draw_rect(pymupdf.Rect(20, 100, 260, 320), color=None, fill=(1, 1, 1))
    page.insert_text((37, 126), "Gross Sales Value", fontsize=13.5)
    page.insert_text((72, 300), "2009", fontsize=13.5)
    page.insert_text((60, 450), "Some running text of the slide", fontsize=14)
    return doc, page


def test_text_set_on_top_in_the_same_type_and_place_as_painted_out_text_stays():
    from app.extraction.pdf import text_layer_words
    from app.render import pages
    doc, page = _repainted_chart_page()
    words, _t, _b = text_layer_words(page)
    text = " ".join(w.text for w in words)
    assert "Gross Sales Value" in text and "Segment" not in text and "EBIT" not in text
    assert text.split().count("2009") == 1
    texts = " ".join(p.text for p in pages.page_pieces(page, {"figures": {}}, 1))
    # (a number the schema holds no figure for stays in the artwork: only the words are checked here)
    assert "Gross Sales Value" in texts and "Segment" not in texts and "EBIT" not in texts


def test_a_question_that_stops_mid_phrase_carries_on_past_the_picture_in_its_way():
    from app.extraction.schema_builder import _heading_tails
    q = _tline("heading", "Q21. Please explain the philosophy & Environment, Social &", 58, 453, 12, True)
    pic = layout.ChartEl((68, 478, 552, 628), False, [], [])
    tail = _tline("paragraph", "Governance (ESG) credentials.", 89, 631, 12, True)
    note = _tline("paragraph", "*Gross Sales Value for continuing business", 76, 662, 9, False)
    got = _heading_tails([q, pic, tail, note])
    assert [type(e).__name__ for e in got] == ["TextEl", "ChartEl", "TextEl"]
    assert " ".join(w.text for w in got[0].words).endswith("Social & Governance (ESG) credentials.")
    # a finished heading, or a line in other type, stays where it is
    done = _tline("heading", "Q20. What is the Dividend policy?", 58, 453, 12, True)
    assert len(_heading_tails([done, pic, tail])) == 3
    plain = _tline("paragraph", "Governance (ESG) credentials.", 89, 631, 12, False)
    assert len(_heading_tails([q, pic, plain])) == 3
    assert len(_heading_tails([q, pic, tail], keep=(q,))) == 3


def test_a_question_the_faq_index_skips_still_opens_its_own_chapter():
    secs = []
    for k, pg in ((1, 3), (2, 4), (3, 4), (4, 5)):
        t = f"Q{k}. What is question number {k}?"
        secs.append({"id": f"s{k}", "type": "other", "heading": [{"t": t}], "heading_text": t, "slug": f"q{k}", "source": {"page": pg},
                     "blocks": [{"id": f"b{k}", "type": "paragraph", "runs": [{"t": "An answer."}], "source": {"page": pg}}]})
    links = {"t1": {"1": "q1", "2": "q2", "4": "q4"}}                 # the index skips Q3
    got = site.report_chapters(secs, None, links)
    assert got and len(got) == 4
    # a part of a question ("(b) …" under "Q2. (a) …") is no question of its own: it stays in
    # its question's chapter, as its mark is not of the listed entries' form
    part = {"id": "s9", "type": "other", "heading": [{"t": "(b) And the second part?"}], "heading_text": "(b) And the second part?",
            "slug": "b-part", "source": {"page": 4},
            "blocks": [{"id": "b9", "type": "paragraph", "runs": [{"t": "Its answer."}], "source": {"page": 4}}]}
    got = site.report_chapters(secs[:2] + [part] + secs[2:], None, links)
    assert got and len(got) == 4 and "s9" not in [c["start_id"] for c in got]
    assert "s9" in got[1]["section_ids"]                                   # in Q2's chapter
    # a contents table of plain titles is followed as it is
    plain = [dict(s, heading_text=f"Chapter {k}", heading=[{"t": f"Chapter {k}"}]) for k, s in enumerate(secs, 1)]
    got = site.report_chapters(plain, None, links)
    assert got and len(got) == 3


def test_a_bold_heading_line_at_the_foot_of_a_paragraph_is_a_line_of_its_own():
    from app.extraction.schema_builder import _trailing_heads
    a = _tline("paragraph", "attributable goodwill is included in the Statement of Profit", 51, 509, 9, False)
    b = _tline("paragraph", "and Loss.", 51, 521, 9, False)
    head = _tline("paragraph", "Other Intangible Assets", 51, 533, 9, True)
    para = layout.TextEl("paragraph", a.lines + b.lines + head.lines, 9)
    got = _trailing_heads([para])
    assert [" ".join(w.text for w in e.words) for e in got] == [
        "attributable goodwill is included in the Statement of Profit and Loss.", "Other Intangible Assets"]
    # a bold phrase that carries on the sentence (the line before ends mid-sentence) stays in it
    c = _tline("paragraph", "the asset is shown under", 51, 521, 9, False)
    assert len(_trailing_heads([layout.TextEl("paragraph", a.lines + c.lines + head.lines, 9)])) == 1


def test_a_printed_bar_whose_words_the_page_sets_as_text_is_not_shown_again():
    from app.render.elements import Element
    label = Element("l1", "text", (19, 20, 520, 44), text="Non-Cigarette Businesses: Driving Capital Efficiency")
    bar = Element("p1", "picture", (1, 6, 549, 61), meta={"labels": [label]})
    photo = Element("p2", "picture", (20, 140, 240, 360), meta={"labels": []})
    pill = Element("t1", "text", (40, 500, 560, 520), text="Contribution to Exchequer @ 1.6 lakh cr.")
    strip = Element("p3", "picture", (30, 495, 594, 530), meta={})
    els = [bar, photo, pill, strip]
    none = lambda o: None  # noqa: E731 - nothing can be cut without its words
    flat = lambda o: True  # noqa: E731
    got = site.printed_bars(els, none, flat, "Non-Cigarette Businesses: Driving Capital Efficiency")
    assert got == ["p1", "p3"]
    # a bar that can be cut out without its words, a photo, or a bar with words of its own stays
    assert site.printed_bars(els, lambda o: ("u", "", o.bbox), flat, "Non-Cigarette Businesses: Driving Capital Efficiency") == []
    assert site.printed_bars(els, none, lambda o: False, "Non-Cigarette Businesses: Driving Capital Efficiency") == []
    assert site.printed_bars([bar], none, flat, "Another Title") == []


def test_a_slide_drawn_as_a_picture_is_titled_by_its_title_bar_not_a_larger_panel_name():
    bar = _words("Creating Impactful Communications", 10, 27, 22)
    panel = _words("Immersive Mass Media Content", 480, 110, 24)
    other = _words("Puja for India Wellbeing", 480, 300, 24)
    pic = layout.ChartEl((0, 0, 960, 541), False, [], bar + panel + other)
    assert " ".join(w.text for w in title_on_picture([pic], 16.0, 540)) == "Creating Impactful Communications"


def test_a_name_set_clearly_larger_lower_down_beats_a_row_of_small_labels():
    labels = _words("Economic", 51, 76, 16) + _words("Social", 446, 76, 16)
    kpi = _words("Injury Rate", 786, 258, 26)
    name = _words("Triple", 40, 473, 45, h=51) + _words("Bottomline", 40, 520, 45, h=51) + _words("Performance", 40, 569, 45, h=51)
    pic = layout.ChartEl((22, 0, 1161, 821), False, [], labels + kpi + name)
    assert " ".join(w.text for w in title_on_picture([pic], 9.0, 842)) == "Triple Bottomline Performance"


def test_a_column_of_a_graphic_with_its_own_text_over_it_is_a_unit_of_its_own():
    chart = _block("ch", "chart", (30, 205, 564, 830))
    cells = [_block(f"c{i}", "paragraph", (666, 222 + 25 * i, 760, 232 + 25 * i), "India Tobacco Division") for i in range(6)]
    intro = _block("in", "paragraph", (662, 163, 1095, 183), "by the Chief Executives of Divisions, Strategic Business Units")
    s1 = _section("s1", "Anchored on the values", (40, 170, 476, 186), [chart])
    s2 = _section("s2", "Executive Management", (662, 147, 773, 158), [intro] + cells)
    bl = s1["blocks"] + s2["blocks"]
    parts = site.graphic_parts([chart] + cells, [30, 205, 760, 830], bl, [s1, s2])
    assert [ids[0] for _b, ids in parts] == ["ch", "c0"]
    assert parts[1][0][0] == 666 and parts[0][0][2] == 564
    # without text of its own over a column, side-by-side pictures and labels stay one unit
    s2b = _section("s2", "Executive Management", (662, 147, 773, 158), cells)
    assert len(site.graphic_parts([chart] + cells, [30, 205, 760, 830], s1["blocks"] + cells, [s1, s2b])) == 1


def test_a_bold_line_over_running_text_is_a_heading_but_not_a_bold_date_or_a_lone_bold_page():
    from app.render import story
    body = " ".join(["word"] * 60)
    y = [60]

    def para(bid, text, bold=False, figure=False, page=1, lines=1, gap=14):
        runs = [{"t": text, "b": True} if bold else {"t": text}]
        if figure:
            runs.append({"f": "p1f1", "b": True})
        top = y[0] + gap
        y[0] = top + 11 * lines
        return {"id": bid, "type": "paragraph", "runs": runs, "source": {"page": page, "bbox": [64, top, 540, y[0]]}}
    blocks = [para("h1", "Media Statement", True), para("d1", "November", True, figure=True),
              para("t1", body, lines=5), para("h2", "FMCG – CIGARETTES", True), para("t2", body, lines=5),
              para("x1", "A whole sentence set in bold.", True), para("t3", body, lines=5),
              para("h3", "Tight bold line", True, gap=1), para("t4", body, lines=5),
              para("n1", "Note: a lead-in", True), para("t5", body, lines=5)]
    got = story.heading_like({"sections": [{"id": "s1", "blocks": blocks}]})
    # only the bold line standing alone over running text: not one over another bold line, nor one
    # set tight under the text above it, nor a sentence or a lead-in
    assert got == {"h2"}
    # on a page with little running text (a slide), bold labels stay as they are
    y[0] = 60
    slide = [para("h1", "Risk Description", True, page=2), para("t1", "Short text here.", page=2)]
    assert story.heading_like({"sections": [{"id": "s1", "blocks": slide}]}) == set()


def test_a_heading_carried_on_with_a_bracketed_note_opens_no_new_heading():
    from app.extraction.schema_builder import _continued_headings
    secs = [{"id": "s1", "heading": [{"t": "1. Material Accounting Policies"}], "heading_text": "1. Material Accounting Policies"},
            {"id": "s2", "heading": [{"t": "1. Material Accounting Policies (Contd.)"}],
             "heading_text": "1. Material Accounting Policies (Contd.)"},
            {"id": "s3", "heading": [{"t": "Revenue (Note 21)"}], "heading_text": "Revenue (Note 21)"}]
    secs[1]["source"] = {"page": 2, "bbox": [50, 150, 215, 160]}
    secs[1]["blocks"] = [{"id": "b7", "type": "paragraph", "runs": [{"t": "Text."}], "source": {"page": 2}}]
    _continued_headings(secs)
    assert [s["heading_text"] for s in secs] == ["1. Material Accounting Policies", "", "Revenue (Note 21)"]
    # the line is the PDF's text all the same: it stays, where it is printed, as a paragraph
    first = secs[1]["blocks"][0]
    assert first["type"] == "paragraph" and first["runs"] == [{"t": "1. Material Accounting Policies (Contd.)"}]
    assert first["source"] == {"page": 2, "bbox": [50, 150, 215, 160]} and first["id"] == "b8"


def test_a_running_header_set_as_a_heading_heads_only_its_first_page():
    import pymupdf
    from app.extraction.schema_builder import extract
    doc = pymupdf.open()
    for k in range(4):
        page = doc.new_page(width=595, height=842)
        page.insert_text((40, 80), "Notes to the Financial Statements", fontsize=14)
        page.insert_text((40, 120), f"{k + 1}. Topic number {k + 1}", fontsize=11)
        for j in range(12):
            page.insert_text((40, 150 + 12 * j), "Running text of the notes goes on here across the line", fontsize=9)
    meta = {"company_name": "Example Ltd", "report_type": "investor_presentation", "fiscal_year": 2026, "period": "q2",
            "currency": "INR", "reporting_unit": "₹ crore"}
    schema, _ = extract(doc.tobytes(), meta)
    heads = [s["heading_text"] for s in schema["sections"] if s.get("heading_text")]
    assert heads.count("Notes to the Financial Statements") == 1


def test_a_heading_whose_sentence_runs_on_into_the_next_line_is_one_block():
    from app.extraction.schema_builder import _heading_runons
    a = _tline("heading", "Anchored on the values of trusteeship, transparency, ethical corporate", 40, 170, 14, False)
    b = _tline("paragraph", "citizenship, empowerment & accountability and control.", 40, 188, 14, False)
    got = _heading_runons([a, b])
    assert len(got) == 1 and got[0].kind == "paragraph" and len(got[0].lines) == 2
    # a heading's own length stays a heading
    c = _tline("heading", "Building a Future-Forward", 40, 170, 14, False)
    d = _tline("paragraph", "enterprise for all", 40, 188, 14, False)
    got = _heading_runons([c, d])
    assert len(got) == 1 and got[0].kind == "heading"
    # a line starting in upper case, or in other type, is the text under the heading
    e = _tline("paragraph", "The Board is a balanced Board.", 40, 188, 14, False)
    assert len(_heading_runons([c, e])) == 2
    f = _tline("paragraph", "enterprise for all", 40, 188, 9, False)
    assert len(_heading_runons([c, f])) == 2


def test_a_picture_shown_as_printed_lists_its_words_for_screen_readers_only():
    from app.render import ai_layout
    from app.render.elements import Element

    def label(i, box, text):
        return Element(i, "text", box, text=text, html=text, size=10.0, safe=True, lines=1)
    labels = [label("l1", (40, 60, 60, 70), "11.4"), label("l2", (100, 80, 120, 90), "7.7"),
              label("l3", (35, 150, 70, 160), "Sep-25"), label("l4", (95, 150, 130, 160), "Sep-26"),
              label("l5", (30, 20, 140, 32), "CPI WPI")]
    pic = Element("p1", "picture", (20, 10, 200, 170), meta={"labels": labels})
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic],
                            crop_url=lambda e: f"crop/{e.id}", W=960, H=540)
    # the words in its pixels are not shown a second time; the values with their categories are
    assert '<div class="ai-pic-text sr-only"><p class="ai-pic-words">CPI WPI</p></div>' in html
    assert "<dt>Sep-25</dt><dd>11.4</dd>" in html and 'class="ai-pic-text" style=' in html


def test_words_laid_over_a_picture_never_close_up():
    import re
    from app.render import pages
    fam, weight, italic, stem = pages.face_for("Calibri", 0)
    text = "Well-established player in"
    natural = pages.measure(text, stem, weight, 10.0)
    # the PDF sets the line much tighter than our face: the gaps keep an eighth of the size
    p = pages.Piece(0, natural * 0.75, 20, 10.0, 0, stem, weight, italic, fam, text)
    html = pages.piece_html(p, 600, 400, {})
    ws = float((re.search(r"--ws:(-?[\d.]+)", html) or [None, "0"])[1])
    assert ws * 10.0 + pages.measure(" ", stem, weight, 10.0) >= 0.12 * 10.0 - 0.01


def test_a_rebuilt_page_repeating_the_heading_over_it_shows_it_once():
    page = ('<section class="ai-page"><div class="ai-panel"><h2 class="ai-h ai-h-a"><strong>Driving Digital Engagement'
            '</strong></h2></div><ul class="ai-chips"><li>Educating &amp; Engaging Consumers</li></ul></section>')
    got = site.unrepeated_title(page, "Driving Digital Engagement")
    assert "<h2" not in got and "ai-panel" not in got and "Educating &amp; Engaging Consumers" in got
    # another first heading stays
    assert site.unrepeated_title(page, "Creating Brand Love") == page


def test_a_page_of_notes_is_not_titled_by_its_first_note():
    from app.extraction.page_titles import title_element
    first = _tline("paragraph", "1. The unaudited results were reviewed by the Audit Committee and approved", 31, 65, 9.8, False)
    notes = [first] + [layout.TextEl("paragraph", _tline("p", f"{k}. The continuing brand building costs are reflected", 31, 65 + 40 * k, 9.8, False).lines
                                     + _tline("p", "under other expenses stated above in the results", 57, 77 + 40 * k, 9.8, False).lines, 9.8)
                       for k in range(2, 8)]
    # the report's body is its small table type (7 pt): the notes' 9.8 pt is the page's own text
    assert title_element(notes, 6.96, 792) is None
    # a slide whose other lines are headings in the title's own type keeps its title
    lines = [_tline("heading", f"Statement number {k} of the slide", 31, 120 + 40 * k, 9.8, True) for k in range(8)]
    assert title_element([first] + lines, 6.96, 792) is first
    head = _tline("heading", "Notes to the Results", 31, 30, 14, True)
    assert " ".join(w.text for w in title_element([head] + notes, 6.96, 792).words) == "Notes to the Results"


def test_a_pull_quote_cut_by_the_reader_is_one_passage_again():
    from app.extraction.schema_builder import _heading_runons
    a = layout.TextEl("paragraph", _tline("p", "This year, the Company achieved two significant", 62, 583, 12, False).lines
                      + _tline("p", "milestones - its debut on the CDP Forest ‘A", 62, 598, 12, False).lines, 12)
    b = layout.TextEl("heading", _tline("h", "List’ and becoming the first company in India", 62, 612, 12, False).lines
                      + _tline("h", "to attain the FSA 3.0", 62, 626, 12, False).lines, 12)
    c = layout.TextEl("heading", _tline("h", "Silver benchmark for advancing sustainable farming,", 62, 640, 12, False).lines
                      + _tline("h", "traceability and farmer incomes.", 62, 654, 12, False).lines, 12)
    got = _heading_runons([a, b, c])
    assert len(got) == 1 and got[0].kind == "paragraph"
    # a title over its subtitle, both a heading's length, stays two headings
    t = _tline("heading", "Cutting-edge R&D capability", 20, 20, 24, True)
    u = _tline("heading", "Life Sciences & Technology Centre", 20, 46, 24, True)
    assert len(_heading_runons([t, u])) == 2


def test_a_title_less_slide_is_judged_against_its_own_smaller_text():
    from app.extraction.page_titles import picture_titles
    banner = layout.ChartEl((0, 0, 960, 99), False, [], _words("AWARDS & ACCOLADES", 355, 41, 22))
    caps = [_tline("paragraph", "World Business and Development Award at the Summit", 64, 269 + 30 * k, 14, True) for k in range(5)]
    els = [banner] + caps
    # the deck's body is 18 pt: 22 pt is no title by it, but it is a step over the page's own 14 pt
    assert " ".join(w.text for w in picture_titles({13: (els, 18.0, 540)}, {})[13]) == "AWARDS & ACCOLADES"
    # a page whose only text is its banner stays untitled by this rule
    assert 13 not in picture_titles({13: ([banner], 18.0, 540)}, {})


def test_a_label_on_the_band_under_a_photo_is_its_text_not_a_heading():
    from app.extraction.schema_builder import _band_labels
    photo = layout.ChartEl((904, 567, 1152, 738), False, [], [])
    label = _tline("heading", "Social Stewardship", 915, 745, 16, True)
    band = (904, 738, 1152, 790)
    got = _band_labels([photo, label], [band])
    assert got[1].kind == "paragraph"
    # a heading under a photo with no band of its own (a card's title on the page) stays a heading
    assert _band_labels([photo, label], [])[1].kind == "heading"
    # nor does a panel holding both the photo and the heading make it a label
    assert _band_labels([photo, label], [(890, 550, 1160, 800)])[1].kind == "heading"


def test_a_lone_word_set_large_in_a_diagram_does_not_title_the_slide():
    bar = _words("Fuelling Growth through Innovation", 10, 27, 24)
    hub = _words("LSTC", 400, 300, 34)
    pic = layout.ChartEl((0, 0, 960, 541), False, [], bar + hub)
    assert " ".join(w.text for w in title_on_picture([pic], 16.0, 540, top_share=1.0)) == "Fuelling Growth through Innovation"


def test_a_pill_under_a_banner_is_not_the_banners_label_and_a_figure_does_not_run_on():
    from app.extraction.schema_builder import _band_labels, _heading_runons
    banner = layout.ChartEl((0, 0, 960, 80), False, [], [])
    pill = _tline("heading", "Social", 400, 84, 18, True)
    assert _band_labels([banner, pill], [(380, 80, 560, 110)])[1].kind == "heading"
    fig = _tline("paragraph", "70+", 40, 100, 16, True)
    lab = _tline("heading", "Internal stakeholders", 40, 118, 16, True)
    assert len(_heading_runons([fig, lab])) == 2


def test_a_dropped_bar_picture_leaves_its_text_in_place():
    secs = [{"type": "picture", "picture": "p1", "caption": []},
            {"type": "picture", "picture": "p1", "caption": ["t9"]},
            {"type": "media", "picture": "p1", "side": "left", "body": [{"type": "paragraph", "ids": ["t1"]}]},
            {"type": "cards", "cards": [{"title": ["t2"], "body": [], "picture": "p1"}]},
            {"type": "picture", "picture": "p2", "caption": []}]
    got = site._without_picture(secs, "p1")
    assert got == [{"type": "paragraph", "ids": ["t9"]}, {"type": "paragraph", "ids": ["t1"]},
                   {"type": "cards", "cards": [{"title": ["t2"], "body": [], "picture": None}]},
                   {"type": "picture", "picture": "p2", "caption": []}]


def test_a_bold_line_first_under_its_sections_heading_or_ending_a_run_of_bold_labels_is_no_heading():
    from app.render import story
    body = " ".join(["word"] * 60)

    def para(bid, text, top, bold=False, lines=1, x=64):
        return {"id": bid, "type": "paragraph", "runs": [{"t": text, "b": True} if bold else {"t": text}],
                "source": {"page": 1, "bbox": [x, top, 540, top + 11 * lines]}}
    # "1. Material Accounting Policies" over "Statement of Compliance": the bold line leads its
    # section's text (a lone number before it changes nothing); a later one stands alone: a heading
    note = {"id": "s1", "heading": [{"t": "1. Material Accounting Policies"}], "blocks": [
        para("n", "1", 60), para("a", "Statement of Compliance", 90, True), para("t1", body, 115, lines=5),
        para("b", "Operating Cycle", 190, True), para("t2", body, 215, lines=5)]}
    assert story.heading_like({"sections": [note]}) == {"b"}
    # a run of bold labels one under another at one left edge: the last, with text after it, is
    # one of them, not a heading
    labels = {"id": "s2", "blocks": [para("t0", body, 40, lines=5), para("l1", "Diversity, Equity and Inclusion", 110, True),
                                     para("l2", "Human Rights", 128, True), para("l3", "Learning and Development", 146, True),
                                     para("t3", body, 175, lines=5)]}
    assert story.heading_like({"sections": [labels]}) == set()
    # set apart from the label over it (more than a line and a half), the bold line is a heading
    labels["blocks"][3] = para("l3", "Learning and Development", 160, True)
    assert story.heading_like({"sections": [labels]}) == {"l3"}


def test_a_heading_set_on_its_icon_tile_keeps_the_smaller_line_under_it_as_its_subheading():
    from app.extraction.schema_builder import _heading_art_only
    sec = {"heading": [{"t": "World-Class Talent"}], "source": {"page": 11, "bbox": [237, 172, 331, 208]},
           "blocks": [{"type": "chart", "extracted": False, "source": {"page": 11, "bbox": [284, 193, 377, 301]}}]}
    assert _heading_art_only(sec)
    # a picture away from the heading, a chart read for its values, or any text is content
    away = {**sec, "blocks": [{"type": "chart", "extracted": False, "source": {"page": 11, "bbox": [400, 300, 500, 400]}}]}
    read = {**sec, "blocks": [{"type": "chart", "extracted": True, "points": [{}], "source": {"page": 11, "bbox": [284, 193, 377, 301]}}]}
    text = {**sec, "blocks": sec["blocks"] + [{"type": "paragraph", "runs": [{"t": "x"}], "source": {"page": 11, "bbox": [237, 310, 330, 320]}}]}
    assert not any(_heading_art_only(s) for s in (away, read, text))
    # a logo at the page's top that the heading merely touches is the page's, not the heading's
    logo = {"heading": [{"t": "Ten Years at a Glance"}], "source": {"page": 1, "bbox": [34, 89, 254, 115]},
            "blocks": [{"type": "chart", "extracted": False, "source": {"page": 1, "bbox": [24, 0, 88, 100]}}]}
    assert not _heading_art_only(logo)


def test_running_text_under_one_column_of_a_graphic_beside_a_taller_drawing_stays_text():
    # a spread: a framework (left) over three columns of running text, a taller drawing (right)
    # reaching down beside that text; the text lies in the graphic's box, on none of its pictures
    words = " ".join(["word"] * 30)
    left = _block("L", "chart", (0, 100, 579, 494))
    right = _block("R", "chart", (633, 309, 1162, 717))
    labels = [_block(f"f{i}", "paragraph", (700 + 90 * i, 295, 760 + 90 * i, 306), "Future Tech") for i in range(4)]
    inside = _block("p1", "paragraph", (40, 496, 195, 590), words)            # wholly in the box
    below = _block("p2", "paragraph", (387, 532, 540, 794), words)            # reaching past it
    members = [left, right] + labels + [inside]
    box = [0, 100, 1162, 717]
    bl = [left, inside, below] + labels + [right]
    parts = site.graphic_parts(members, box, bl, [])
    shown = {i for _b, ids in parts for i in ids}
    assert len(parts) == 2 and "p1" not in shown and "p2" not in shown
    assert all(b[3] <= 494 + 1 for b, ids in parts if "L" in ids)            # the framework alone
