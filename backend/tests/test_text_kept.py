"""Every word of a PDF page reaches its web page as text: a short value or label ("30", "12",
"3X") is the page's text like any other (only the page's furniture and stray marks are left
out), a line set level with a running footer bar stays, and every word set on a picture is laid
back over its cut-out (the artwork lost it)."""

from __future__ import annotations

import pymupdf

from app.render import ai_layout, pages as pages_mod, web_layout
from app.render.elements import Element, _mark_furniture, stray


def _t(id_, box, text, **meta) -> Element:
    return Element(id_, "text", box, text=text, html=text, size=12.0, safe=True, lines=1, meta=dict(meta))


# ------------------------------------------------------------------ short text is text


def test_a_short_value_is_the_pages_text_and_only_furniture_or_a_mark_is_stray():
    assert not stray(_t("t1", (125, 420, 141, 436), "30"))           # "Established 30 green buildings"
    assert not stray(_t("t2", (300, 280, 330, 300), "3X"))
    assert not stray(_t("t3", (300, 280, 330, 300), "12"))
    assert stray(_t("t4", (900, 520, 905, 530), "|"))
    assert stray(_t("t5", (939, 525, 952, 537), "30", furniture=True))


def test_the_page_number_set_aside_by_the_extractor_is_furniture_a_value_is_not():
    schema = {"pages": [{"page": 30, "excluded_header_footer": [
        {"text": "30", "bbox": [939.4, 524.8, 951.5, 536.8]},                       # the page number
        {"text": "2019", "bbox": [100, 300, 120, 310], "reason": "axis_tick"}]}]}  # a chart's tick: no furniture
    num = _t("t1", (939.4, 524.8, 951.5, 536.8), "30")
    val = _t("t2", (125, 420, 141, 436), "30")
    tick = _t("t3", (100, 300, 120, 310), "2019")
    line = _t("t4", (900, 520, 952, 537), "Source: ITC 30")
    _mark_furniture([num, val, tick, line], schema, 30)
    assert num.meta.get("furniture") and not val.meta.get("furniture")
    assert not tick.meta.get("furniture") and not line.meta.get("furniture")


def test_the_built_in_layout_keeps_a_short_value_and_leaves_out_the_page_number():
    title = _t("t1", (7, 27, 354, 51), "A Global Exemplar in Sustainability")
    value = _t("t2", (125, 420, 141, 436), "30")
    page_no = _t("t3", (939, 525, 952, 537), "30", furniture=True)
    secs, _drawn = web_layout.auto_layout([title, value, page_no])
    ids = {i for s in secs for i in ai_layout._section_ids(s)}
    assert "t2" in ids and "t3" not in ids


def test_a_short_value_the_model_skips_or_leaves_out_comes_back():
    title = _t("t1", (7, 27, 354, 51), "Our businesses")
    twelve = _t("t2", (306, 286, 326, 308), "12")
    pct = _t("t3", (400, 286, 440, 308), "80%")
    page_no = _t("t4", (939, 525, 952, 537), "6", furniture=True)
    layout = {"sections": [{"type": "heading", "level": 2, "ids": ["t1"]},
                           {"type": "skip", "ids": ["t3", "t4"]}]}
    secs = ai_layout.validate(layout, [title, twelve, pct, page_no])
    ids = [i for s in secs for i in ai_layout._section_ids(s)]
    assert "t2" in ids and "t3" in ids and "t4" not in ids


# ------------------------------------------------------------------ the running footer band


def test_a_line_level_with_a_running_footer_bar_stays_the_pages():
    """A slide template's footer bar (the page number on it, at the right) is drawn on every
    page; on one page a footnote is set at the left, level with the bar. The band ends above the
    bar on the other pages, and never above that footnote."""
    doc = pymupdf.open()
    for n in range(1, 7):
        p = doc.new_page(width=960, height=540)
        p.draw_rect(pymupdf.Rect(800, 521.4, 960, 540), color=None, fill=(0, 0.08, 0.24))
        p.insert_text((940, 535), str(n), fontsize=12, color=(1, 1, 1))
        p.insert_text((60, 300), "Body text of the slide", fontsize=14)
        if n == 3:
            p.insert_text((21, 529), "Figures above denote Annual Consumer Spends", fontsize=11)
    bands = pages_mod.running_bands(doc, range(1, 7))
    assert bands[1][1] <= 521.4                      # the bar and its number are furniture
    foot_top = doc[2].search_for("Figures above")[0].y0
    assert foot_top < bands[3][1] - 0.5             # web_layout.auto_layout keeps the footnote


# ------------------------------------------------------------------ words set on a picture


def _piece(text, x0, x1, baseline, size):
    return pages_mod.Piece(x0, x1, baseline, size, 0, "x", 400, False, "x", text)


def test_every_word_set_on_a_picture_is_laid_over_its_cut_out_whole():
    """A diagram's label "ICML Network" is set at its very top: the label's box (from the text
    layer) starts a point below the top of its letters. The word is lifted out of the artwork, so
    it is laid back over the cut-out, and the cut-out reaches up to the whole of it."""
    icml = _piece("ICML Network", 224, 331, 114.5, 16.0)
    inner = _piece("Fresher Products", 230, 330, 160, 14.0)
    beside = _piece("Creating Structural Advantage", 492, 792, 48, 24.0)       # the title bar: not on it
    box = (59, 100, 870, 498)
    assert pages_mod.words_on(box, [icml, inner, beside]) == [icml, inner]
    grown = pages_mod.words_reach(box, [icml, inner, beside], top=0.0, bottom=540.0)
    assert grown[1] <= icml.baseline - icml.size and grown[1] >= 0.0
    assert grown[0] == 59 and grown[2] == 870 and grown[3] == 498


def test_a_cut_out_never_grows_past_the_drawn_part_of_the_page():
    edge = _piece("Revenue", 150, 200, 92, 16.0)
    grown = pages_mod.words_reach((50, 80, 300, 300), [edge], top=79.0, bottom=310.0)
    assert grown[1] == 79.0


# ------------------------------------------------------------------ numbers kept with their words


def test_a_badge_number_joins_the_line_it_numbers():
    from app.render.elements import _badge_marks
    one = _t("t1", (234, 441, 240, 451), "2", bg="#45559c", bg_box=(229.7, 438.5, 244.1, 452.9))
    item = _t("t2", (254, 441, 401, 451), "Education and Stationery Products")
    far = _t("t3", (600, 441, 700, 451), "Elsewhere on the row")
    out = _badge_marks([one, item, far])
    assert [e.text for e in out] == ["2 Education and Stationery Products", "Elsewhere on the row"]
    assert out[0].bbox[0] == 234 and out[0].meta.get("marker") == "2"
    # a label bar (wider than a badge) is no marker
    bar = _t("t4", (20, 100, 40, 112), "Q1", bg="#002060", bg_box=(10, 98, 200, 114))
    assert len(_badge_marks([bar, _t("t5", (60, 100, 200, 112), "Results")])) == 2


def test_a_figure_set_in_two_spans_is_shown_as_text_whole():
    """"₹" set in a font of its own, then "808.67" in the text face: the extractor read one
    figure; the web page shows it as one figure, its sign with it, not as a picture of an
    unchecked number."""
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=400)
    p.insert_text((50, 100), "$", fontsize=20, fontname="helv")
    p.insert_text((62, 100), "808.67", fontsize=20, fontname="tibo")
    p.insert_text((50, 130), "Gross Revenue", fontsize=12, fontname="helv")
    x0 = p.search_for("$")[0].x0
    x1 = p.search_for("808.67")[0].x1
    schema = {"figures": {"p1f1": {"id": "p1f1", "raw": "$808.67", "value": "808.67", "status": "active",
                                   "source": {"page": 1, "bbox": [x0, 80, x1, 105]}}}}
    pieces = pages_mod.page_pieces(p, schema, 1)
    fig = [q for q in pieces if q.fid == "p1f1"]
    assert len(fig) == 1 and fig[0].text == "$808.67" and abs(fig[0].x0 - x0) < 1
    assert len(fig[0].chars) == 7                     # both spans' glyphs are lifted from the artwork


def test_a_value_with_no_category_is_not_listed_again_under_its_overlay():
    lb = _t("l1.1", (125, 420, 141, 436), "30")
    pic = Element("p1", "picture", (101, 334, 857, 517), meta={"labels": [lb]})
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic], crop_url=lambda e: f"crop/{e.id}",
                            W=960, H=540, overlay=lambda e: ("clean/p1", '<span class="w">30</span>', e.bbox))
    assert html.count(">30<") == 1 and "ai-chart-vals" not in html


# ------------------------------------------------------------------ a passage over a chart picture


def test_the_end_of_a_passages_line_over_a_chart_picture_stays_the_passages():
    """A paragraph's last line runs on over the top of a chart drawn as a picture ("...leading to a
    progressive | improvement in margins during FY26." with the picture starting under it): the
    chart takes its own values and the line stays whole in the paragraph; the chart's area is
    the picture and its own words, not the margin round it."""
    from app.extraction import layout
    from app.extraction.pdf import PageData, Word

    def line(text, x, y, size=12.0):
        out, cx = [], x
        for t in text.split():
            w = Word(t, (cx, y, cx + 0.5 * size * len(t), y + size), 1.0, size, False)
            out.append(w)
            cx = w.bbox[2] + 0.3 * size
        return out
    para = line("calibrated pricing actions leading to a", 89, 296) + line("progressive improvement in margins during FY26.", 89, 325)
    vals = line("10.2%", 355, 378, 10.0) + line("9.7%", 420, 420, 10.0)
    picture = (146.0, 345.0, 492.0, 529.0)
    p = PageData(11, 595, 842, "text_layer", para + vals, "test", image_regions=[picture])
    els = layout.analyse_page(p, set(), 12.0)
    (chart,) = [e for e in els if isinstance(e, layout.ChartEl)]
    texts = " ".join(w.text for e in els if isinstance(e, layout.TextEl) for w in e.words)
    assert "improvement in margins during FY26." in texts
    assert {w.text for w in chart.labels} == {"10.2%", "9.7%"} and not chart.axis and not chart.title
    assert chart.bbox[1] >= 344.0


def test_a_headings_wrapped_line_at_a_charts_top_stays_the_headings():
    """"Q7. What has been ... over the last" / "decade?": the heading's second line is set at the
    very top of the chart drawn under it. It is the heading's, not the chart's name, and the
    chart's area starts under it."""
    from app.extraction import layout
    from app.extraction.pdf import PageData, Word

    def line(text, x, y, size=12.0, bold=False):
        out, cx = [], x
        for t in text.split():
            w = Word(t, (cx, y, cx + 0.5 * size * len(t), y + size), 1.0, size, bold)
            out.append(w)
            cx = w.bbox[2] + 0.3 * size
        return out
    head = line("Q7.", 57.6, 75.5, bold=True) + line(
        "What has been the financial performance track record of the Company over the last", 89.3, 75.5, bold=True)
    wrap = line("decade?", 89.2, 90.1, bold=True)
    vals = line("24,000", 150, 200, 9.0) + line("31,000", 250, 180, 9.0) + line("38,000", 350, 160, 9.0)
    years = line("FY17", 150, 290, 9.0) + line("FY21", 250, 290, 9.0) + line("FY26", 350, 290, 9.0)
    p = PageData(6, 595, 842, "text_layer", head + wrap + vals + years, "test", chart_regions=[(82.3, 89.4, 564.5, 305.8)])
    els = layout.analyse_page(p, set(), 12.0)
    (chart,) = [e for e in els if isinstance(e, layout.ChartEl)]
    assert "decade?" not in {w.text for w in chart.labels + chart.axis + chart.title}
    texts = [" ".join(w.text for w in e.words) for e in els if isinstance(e, layout.TextEl)]
    assert any("decade?" in t for t in texts)
    assert chart.bbox[1] > 100.0


def test_a_charts_own_words_are_laid_over_its_picture_as_text():
    """A chart the extractor read keeps its words in its picture — laid over the cut-out as
    text where they are printed (not only as pixels), and not listed again under it."""
    vals = [_t("l1.1", (215, 110, 317, 176), "Carbon Positive", in_chart=True),
            _t("l1.2", (210, 245, 322, 277), "15 years", in_chart=True)]
    pic = Element("p1", "picture", (174, 69, 824, 318), meta={"labels": vals})
    words = '<span class="w">Carbon Positive</span> <span class="w">15 years</span>'
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic], crop_url=lambda e: f"crop/{e.id}",
                            W=960, H=540, overlay=lambda e: ("clean/p1", words, e.bbox))
    assert 'src="clean/p1"' in html and "15 years" in html and "crop/p1" not in html
    assert html.count("15 years") == 1 and "ai-pic-words" not in html


def test_a_page_number_mark_in_the_edge_band_is_furniture_a_row_of_years_is_not():
    schema = {"pages": [{"page": 4, "height": 540.0, "excluded_header_footer": []}]}
    num = _t("t1", (939, 525, 952, 537), "| 4 |")
    years = _t("t2", (100, 500, 400, 512), "2019 2020 2021")
    year = _t("t3", (100, 520, 140, 532), "2026")
    mid = _t("t4", (300, 250, 320, 262), "4")
    _mark_furniture([num, years, year, mid], schema, 4)
    assert num.meta.get("furniture")
    assert not any(x.meta.get("furniture") for x in (years, year, mid))


def test_a_footnote_level_with_the_page_number_stays_the_pages():
    """"*Alliance for Water Stewardship" is set at the foot of the page beside its page number
    "| 6", at the same height: the band's edge goes below the footnote, not above it."""
    doc = pymupdf.open()
    for n in range(1, 7):
        p = doc.new_page(width=960, height=540)
        p.insert_text((930, 535), f"| {n}", fontsize=12)
        p.insert_text((60, 300), "Body text of the slide", fontsize=14)
        if n == 4:
            p.insert_text((700, 534), "*Alliance for Water Stewardship", fontsize=11)
    bands = pages_mod.running_bands(doc, range(1, 7))
    foot = doc[3].search_for("Alliance")[0]
    assert foot.y0 < bands[4][1] - 0.5 and bands[4][1] >= foot.y1
    assert bands[2][1] < 524                                  # elsewhere the page number is cut off
