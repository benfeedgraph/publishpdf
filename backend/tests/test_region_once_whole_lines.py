"""A page region is read once: a picture laid on its own shadow (two overlapping images) is one
picture, and a line of words is a region's whole or not at all — a caption set across a chart's
or a picture's edge stays the page's text, never cut in two."""
from __future__ import annotations

import pymupdf

from app.extraction import layout, pdf


def _pixmap(w: int, h: int, grey: int) -> pymupdf.Pixmap:
    pm = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    pm.clear_with(grey)
    return pm


def _slide() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    # a picture on its soft shadow: the shadow a larger image under it, a margin all round
    page.insert_image(pymupdf.Rect(20, 50, 340, 276), pixmap=_pixmap(40, 28, 200))
    page.insert_image(pymupdf.Rect(36, 66, 318, 251), pixmap=_pixmap(300, 200, 90))
    # its caption, on the line just under the picture, crossing the shadow's bottom edge
    page.insert_text((80, 284), "Increasing affluence", fontsize=14)
    # a bar chart; the caption of the picture beside it runs into the margin over its bars
    for x0, y0 in ((500, 360), (560, 330), (620, 300), (680, 270)):
        page.draw_rect(pymupdf.Rect(x0, y0, x0 + 30, 470), color=None, fill=(0.2, 0.4, 0.7))
    for x, v in ((505, "28%"), (565, "31%"), (625, "35%"), (685, "40%")):
        page.insert_text((x, (360, 330, 300, 270)[(x - 505) // 60] - 6), v, fontsize=12)
    for x, t in ((503, "2000"), (563, "2010"), (623, "2020"), (683, "2030")):
        page.insert_text((x, 486), t, fontsize=12)
    page.insert_text((300, 252), "Median age among the lowest in the world", fontsize=14)
    return doc


def _analysed():
    doc = _slide()
    p = pdf.read_pages(doc, [0])[0]
    return p, layout.analyse_page(p, set(), 12.0)


def test_a_picture_on_its_shadow_is_one_picture_and_its_caption_stays_text():
    p, els = _analysed()
    assert len(p.image_regions) == 2                       # the shadow and the picture
    pictures = [e for e in els if isinstance(e, layout.ChartEl) and e.bbox[0] < 400]
    assert len(pictures) == 1, [e.bbox for e in pictures]  # one region, shown once
    pic = pictures[0]
    assert not pic.axis and not pic.labels and not pic.title
    texts = [" ".join(w.text for w in e.words) for e in els if isinstance(e, layout.TextEl)]
    assert "Increasing affluence" in texts, texts
    cap = next(e for e in els if isinstance(e, layout.TextEl) and e.words[0].text == "Increasing")
    assert pic.bbox[3] <= cap.bbox[1], (pic.bbox, cap.bbox)  # its crop shows no slice of the caption


def test_a_line_across_a_charts_edge_is_never_cut():
    _p, els = _analysed()
    chart = next(e for e in els if isinstance(e, layout.ChartEl) and e.bbox[0] > 400)
    assert [w.text for w in chart.labels] == ["28%", "31%", "35%", "40%"]
    assert not chart.title and not any(w.text in {"lowest", "world"} for w in chart.axis)
    texts = [" ".join(w.text for w in e.words) for e in els if isinstance(e, layout.TextEl)]
    assert "Median age among the lowest in the world" in texts, texts


def test_whole_lines_keeps_a_line_inside_the_region():
    w = lambda t, x0, y0, x1, y1: pdf.Word(t, (x0, y0, x1, y1), 1.0, size=12)  # noqa: E731
    words = [w("Net", 10, 10, 30, 24), w("revenue", 34, 10, 80, 24), w("12", 200, 10, 214, 24)]
    region = (0, 0, 100, 40)
    r, inside = layout._whole_lines(region, words, True, 14.0)
    assert r == region and [x.text for x in inside] == ["Net", "revenue"]
    # the same line run on past the region's side: no word of it is the region's
    words[2] = w("growth", 84, 10, 130, 24)
    _r, inside = layout._whole_lines(region, words, False, 14.0)
    assert inside == []


def _bars_page() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    # a caption bar (a band holding its words) just over the bars
    page.draw_rect(pymupdf.Rect(100, 60, 500, 84), color=None, fill=(0.86, 0.9, 0.95))
    page.insert_text((120, 78), "Low penetration and per capita usage", fontsize=12)
    # four bars drawn as ONE path of outlines (lines, not rectangles)
    sh = page.new_shape()
    for x0, y0 in ((150, 200), (220, 170), (290, 140), (360, 120)):
        sh.draw_polyline([(x0, 260), (x0, y0), (x0 + 24, y0), (x0 + 24, 260), (x0, 260)])
    sh.finish(color=None, fill=(0.68, 0.73, 0.79), closePath=True)
    sh.commit()
    for x, v in ((155, "X"), (225, "2X"), (295, "4X"), (365, "5x")):
        page.insert_text((x, (200, 170, 140, 120)[(x - 155) // 70] - 4), v, fontsize=11)
    return doc


def test_a_path_of_bar_outlines_is_a_chart_whose_margin_stops_at_a_caption_bar():
    regions = pdf._chart_regions(_bars_page()[0])
    assert len(regions) == 1, regions
    x0, y0, x1, y1 = regions[0]
    assert x0 <= 150 and x1 >= 384
    assert y0 >= 84, regions                       # never a slice of the caption bar emptied of its words


def test_each_caption_reads_right_after_its_picture_in_a_row():
    w = lambda t, x0, y0, x1, y1: pdf.Word(t, (x0, y0, x1, y1), 1.0, size=12)  # noqa: E731
    a = layout.ChartEl((0, 40, 300, 270), False, [], [])
    b = layout.ChartEl((320, 40, 640, 270), False, [], [])
    ca = layout.TextEl("paragraph", [[w("Median", 40, 272, 90, 286), w("age", 94, 272, 120, 286)]], 12)
    cb = layout.TextEl("paragraph", [[w("Increasing", 420, 273, 490, 287), w("affluence", 494, 273, 560, 287)]], 12)
    order = layout._order([cb, b, ca, a])
    assert [id(e) for e in order] == [id(a), id(ca), id(b), id(cb)]


def _w(t, x0, y0, x1, y1, size=12.0):
    return pdf.Word(t, (x0, y0, x1, y1), 1.0, size=size)


def test_photos_laid_round_a_title_are_judged_one_by_one():
    # two overlapping photos whose merged box spans the gap where the cover's title is set:
    # the title stays the page's heading, the photos stay pictures of their own
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_image(pymupdf.Rect(20, 20, 450, 200), pixmap=_pixmap(60, 30, 120))
    page.insert_image(pymupdf.Rect(300, 20, 600, 360), pixmap=_pixmap(40, 50, 160))
    page.insert_text((40, 300), "Investor Presentation", fontsize=30)
    page.insert_text((40, 330), "Quarterly results for the period", fontsize=14)
    p = pdf.read_pages(doc, [0])[0]
    els = layout.analyse_page(p, set(), 12.0)
    pictures = [e for e in els if isinstance(e, layout.ChartEl)]
    assert len(pictures) == 2, [e.bbox for e in pictures]
    heads = [" ".join(w.text for w in e.words) for e in els if isinstance(e, layout.TextEl) and e.kind == "heading"]
    assert "Investor Presentation" in heads, heads


def test_a_numeral_set_large_in_a_region_is_no_word_of_the_label_beside_it():
    # a step's "2" set large inside a drawn circle, its name "Connectivity of" just outside it
    words = [_w("2", 784, 197, 800, 233, size=30), _w("Connectivity", 812, 204, 868, 218, size=9),
             _w("of", 870, 204, 879, 218, size=9)]
    region = (767, 173, 815, 369)
    _r, inside = layout._whole_lines(region, words, False, 14.0)
    assert [w.text for w in inside] == ["2"]          # the numeral stays the drawing's


def test_a_large_numeral_at_a_lines_head_lets_the_name_wrap_under_it():
    line = [_w("1", 29, 130, 45, 161, size=28), _w("AI", 66, 126, 84, 146, size=18), _w("Strategy", 89, 126, 161, 146, size=18)]
    assert layout._text_x(line) == 66
    # a number in the line's own type is the line's text
    assert layout._text_x([_w("1", 29, 126, 38, 146, size=18), _w("AI", 44, 126, 62, 146, size=18)]) == 29


def test_running_text_beside_a_drawing_under_the_page_names_no_bar():
    # a passage set left of a drawing that runs under the page: each line runs on into the
    # drawing in words, so none of it is a bar's name
    region = (210, 0, 1191, 842)
    words = []
    for k, (left, right) in enumerate((("profit along with lower", "capital spend of 2025"),
                                       ("In India, the first", "International Debt 10"))):
        y = 100 + 16 * k
        x = 51
        for t in left.split():
            words.append(_w(t, x, y, x + 6 * len(t), y + 12))
            x += 6 * len(t) + 4
        x = 214
        for t in right.split():
            words.append(_w(t, x, y, x + 6 * len(t), y + 12))
            x += 6 * len(t) + 4
    assert layout._names_beside(region, words, 26.0) == region
    # names set left of the bars, each on its value's line, still widen the chart
    bars = [_w("Facewash", 150, 300, 200, 312), _w("24", 214, 300, 226, 312),
            _w("Soap", 170, 320, 200, 332), _w("31", 214, 320, 226, 332)]
    assert layout._names_beside(region, bars, 26.0)[0] < 160
