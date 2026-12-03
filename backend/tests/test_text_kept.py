"""Every word of a PDF page reaches its web page as text: a short value or label ("30", "12",
"3X") is the page's text like any other (only the page's furniture and stray marks are left
out), a line set level with a running footer bar stays, and every word set on a picture is laid
back over its cut-out (the artwork lost it)."""

from __future__ import annotations

import pymupdf

from app.render import ai_layout, pages as pages_mod, site, web_layout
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
    assert site.words_on(box, [icml, inner, beside]) == [icml, inner]
    grown = site.words_reach(box, [icml, inner, beside], top=0.0, bottom=540.0)
    assert grown[1] <= icml.baseline - icml.size and grown[1] >= 0.0
    assert grown[0] == 59 and grown[2] == 870 and grown[3] == 498


def test_a_cut_out_never_grows_past_the_drawn_part_of_the_page():
    edge = _piece("Revenue", 150, 200, 92, 16.0)
    grown = site.words_reach((50, 80, 300, 300), [edge], top=79.0, bottom=310.0)
    assert grown[1] == 79.0
