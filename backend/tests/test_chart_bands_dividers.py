"""A slide's heading bars are no chart; one path of several bars is several bars; a two-line axis
label is one label; a line drawn between two columns makes them read column by column."""
from __future__ import annotations

import pymupdf

from app.extraction import layout, pdf


def _slide() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    navy, green = (0, 0.12, 0.38), (0.66, 0.82, 0.56)
    # heading bars, each holding its own line of words
    for x0, x1, t in ((17, 468, "India one of the fastest growing markets"), (502, 952, "Immense headroom for Growth")):
        page.draw_rect(pymupdf.Rect(x0, 79, x1, 110), color=None, fill=navy)
        page.insert_text((x0 + 8, 101), t, fontsize=20, color=(1, 1, 1))
    page.draw_rect(pymupdf.Rect(15, 312, 465, 344), color=None, fill=navy)
    page.insert_text((22, 335), "Employment", fontsize=20, color=(1, 1, 1))
    # a bar chart: one blue bar, and three green bars drawn as one path
    page.draw_rect(pymupdf.Rect(586, 317, 619, 325), color=None, fill=(0.18, 0.46, 0.71))
    sh = page.new_shape()
    for x0, y0 in ((666, 290), (746, 270), (826, 230)):
        sh.draw_rect(pymupdf.Rect(x0, y0, x0 + 33, 325))
    sh.finish(color=None, fill=green)
    sh.commit()
    for x, v in ((593, "16"), (673, "57"), (754, "84"), (830, "197")):
        page.insert_text((x, 286 if v == "16" else 226), v, fontsize=18)
    for x, t in ((584, "India"), (659, "Global"), (743, "China"), (834, "US")):
        page.insert_text((x, 354), t, fontsize=18)
    page.insert_text((653, 376), "Average", fontsize=18)
    # the line between the two columns, and each column's text
    page.draw_line((480, 90), (480, 500), color=(0.7, 0.7, 0.7), width=1)
    for y in (145, 185, 225, 265):
        page.insert_text((26, y), f"Left column line at {y}", fontsize=18)
    page.insert_text((524, 425), "Growth Drivers: packaging and exports", fontsize=18)
    return doc


def test_heading_bars_are_no_chart_and_one_path_of_bars_is_several_bars():
    page = _slide()[0]
    regions = pdf._chart_regions(page)
    assert len(regions) == 1
    x0, y0, x1, y1 = regions[0]
    assert x0 >= 560 and y0 >= 150, regions          # the bars only, not the heading bars at the top


def test_a_two_line_axis_label_is_one_label_and_columns_read_by_the_divider():
    doc = _slide()
    p = pdf.read_pages(doc, [0])[0]
    assert p.dividers and abs(p.dividers[0][0] - 480) < 2
    els = layout.analyse_page(p, set(), 18.0)
    chart = next(e for e in els if isinstance(e, layout.ChartEl))
    assert "Average" in [w.text for w in chart.axis] and chart.bbox[3] >= 376      # the label's second line is the chart's
    texts = [" ".join(w.text for w in e.words) for e in els if isinstance(e, layout.TextEl)]
    left = [i for i, t in enumerate(texts) if t.startswith("Left column") or t.startswith("India one")]
    right = [i for i, t in enumerate(texts) if t.startswith("Immense") or t.startswith("Growth Drivers")]
    assert max(left) < min(right), texts             # the whole left column, then the right


def test_a_divider_crossed_by_text_divides_nothing():
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.draw_line((300, 40), (300, 360), color=(0, 0, 0), width=1)
    page.insert_text((40, 100), "A line of text running right across the drawn line here", fontsize=14)
    p = pdf.read_pages(doc, [0])[0]
    els = layout.analyse_page(p, set(), 14.0)
    assert len([e for e in els if isinstance(e, layout.TextEl)]) == 1
