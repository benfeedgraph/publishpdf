"""A line chart drawn with strokes (a margin's trend over the years, no bars) is a chart:

  - the extractor reads its area (pdf._line_series): a solid line through four or more points,
    each further right than the last, with numbers set by it, and the axis rule under it;
  - its values and period labels are the chart's words, each value named by the period it
    stands straight over (never a stat card "Avg 21% / 16%");
  - on the web page it is one picture with its values and periods on it, never a strip cut
    short of its last point.
A dashed level line (the average), a connector going back on itself, or a line with no numbers
by it is no chart.
"""

from __future__ import annotations

import pymupdf

from app.extraction import layout
from app.extraction import pdf as pdf_mod
from app.extraction.pdf import read_pages
from app.render.elements import page_elements

W, H = 960.0, 540.0
YEARS = ["FY19", "FY20", "FY21", "FY22", "FY23", "FY24"]
VALUES = ["21%", "21%", "20%", "22%", "25%", "16%"]
XS = [541, 602, 664, 725, 787, 849]
YS = [283, 282, 288, 281, 269, 296]


def margin_chart(*, dashed_series=False, numbers=True) -> pymupdf.Document:
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.insert_text((640, 136), "PBIT Margin", fontname="hebo", fontsize=18)
    pts = [pymupdf.Point(x, y) for x, y in zip(XS, YS)]
    p.draw_polyline(pts, color=(0.66, 0.82, 0.56), width=3, dashes="[6 8] 0" if dashed_series else None)
    p.draw_line(pymupdf.Point(541, 284), pymupdf.Point(849, 284), color=(0, 0.13, 0.38), width=2, dashes="[6 8] 0")
    p.draw_line(pymupdf.Point(510, 343), pymupdf.Point(880, 343), color=(0.85, 0.85, 0.85), width=1)
    if numbers:
        for x, y, v in zip(XS, YS, VALUES):
            p.insert_text((x - 15, y - 14), v, fontname="helv", fontsize=18)
        p.insert_text((822, 272), "Avg 21%", fontname="helv", fontsize=14)
    for x, yr in zip(XS, YEARS):
        p.insert_text((x - 18, 372), yr, fontname="helv", fontsize=17)
    p.insert_text((260, 432), "FY20-24 Cumulative Free Cash Flow generation over Rs 4,000 cr.", fontname="helv", fontsize=17)
    return doc


def test_a_stroked_line_through_the_years_with_its_values_is_a_chart():
    doc = margin_chart()
    [r] = pdf_mod._chart_regions(doc[0])
    assert r[0] <= 530 and r[2] >= 860 and r[3] >= 343           # the line, its values and its axis rule
    page = read_pages(doc)[0]
    charts = [e for e in layout.analyse_page(page, set(), 17.0) if isinstance(e, layout.ChartEl)]
    assert len(charts) == 1
    words = " ".join(w.text for w in charts[0].labels + charts[0].axis + charts[0].title)
    assert all(v in words for v in VALUES) and all(y in words for y in YEARS) and "Avg" in words
    assert not [e for e in layout.analyse_page(page, set(), 17.0) if isinstance(e, layout.StatEl)]


def test_on_the_web_page_the_line_chart_is_one_picture_with_its_values_on_it():
    doc = margin_chart()
    region = pdf_mod._chart_regions(doc[0])[0]
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1, [list(region)])
    [pic] = [e for e in els if e.kind == "picture"]
    labels = " ".join(lb.text for lb in pic.meta.get("labels") or [])
    assert all(v in labels for v in VALUES + YEARS) and "Avg 21%" in labels
    assert pic.bbox[2] >= 870 and pic.bbox[3] >= 372                 # never cut short of its last point
    assert not any(e.kind == "text" and e.text.strip() in YEARS + VALUES for e in els)


def test_a_dashed_line_or_a_line_with_no_numbers_is_no_chart():
    assert pdf_mod._chart_regions(margin_chart(dashed_series=True)[0]) == []
    assert pdf_mod._chart_regions(margin_chart(numbers=False)[0]) == []


def test_a_connector_going_back_on_itself_is_no_chart():
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    p.draw_polyline([pymupdf.Point(100, 100), pymupdf.Point(300, 100), pymupdf.Point(300, 200), pymupdf.Point(150, 200),
                     pymupdf.Point(150, 300)], color=(0.2, 0.4, 0.8), width=2)
    for k in range(4):
        p.insert_text((120 + 40 * k, 150), f"{10 + k}%", fontname="helv", fontsize=12)
    assert pdf_mod._chart_regions(p) == []
