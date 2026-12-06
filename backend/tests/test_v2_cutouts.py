"""Charts shown as the PDF prints them (app/render/cutouts.py, site_v2.plan_units / make_cuts): a
small PDF page made here with a vector bar chart (its title, bars, values and categories), a callout
set inside the chart, a paragraph whose first line runs into the chart's area, and a paragraph under
it. The chart is cut from its own page as an inline SVG holding only its own pieces (and the callout
it holds), its numbers kept as text, each the document's figure."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pymupdf
import pytest

from app import validation
from app.render import cutouts, site_v2
from app.render import theme as theming

THEME = theming.validate({})


def _page():
    d = pymupdf.open()
    pg = d.new_page(width=600, height=400)
    pg.draw_rect(pymupdf.Rect(0, 0, 600, 400), color=None, fill=(1, 1, 1))          # the page's white ground
    pg.insert_text((60, 50), "Revenue by quarter", fontsize=16)                       # the chart's title
    pg.draw_rect(pymupdf.Rect(80, 150, 140, 260), color=None, fill=(0.2, 0.3, 0.7))   # bar Q1
    pg.draw_rect(pymupdf.Rect(200, 110, 260, 260), color=None, fill=(0.2, 0.3, 0.7))  # bar Q2
    pg.insert_text((95, 145), "300", fontsize=11)
    pg.insert_text((215, 105), "345", fontsize=11)
    pg.insert_text((100, 280), "Q1", fontsize=11)
    pg.insert_text((220, 280), "Q2", fontsize=11)
    pg.insert_text((150, 80), "Record high", fontsize=11)                             # a callout inside the chart
    pg.insert_text((250, 200), "Costs rose sharply in the year", fontsize=11)        # another block's line, in the area
    pg.insert_text((250, 330), "as input prices went up.", fontsize=11)
    pg.insert_text((60, 370), "Revenue grew in the second quarter.", fontsize=11)    # the page's text under it
    return d


def _lines(page) -> list[dict]:
    out = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            text = "".join(sp["text"] for sp in ln["spans"]).strip()
            if text:
                out.append({"text": text, "bbox": [round(v, 2) for v in ln["bbox"]]})
    return out


@pytest.fixture(scope="module")
def built():
    d = _page()
    pdf = d.tobytes()
    lines = _lines(d[0])
    by_text = {}
    text_pieces = []
    for k, ln in enumerate(lines, 1):
        pid = f"p1-t{k}"
        by_text[ln["text"]] = pid
        text_pieces.append({"id": pid, "text": ln["text"], "bbox": ln["bbox"]})
    drawings = [{"id": "p1-d1", "bbox": [0, 0, 600, 400]}, {"id": "p1-d2", "bbox": [80, 150, 140, 260]},
                {"id": "p1-d3", "bbox": [200, 110, 260, 260]}]
    pieces = [{"page": 1, "pieces": {"text": text_pieces, "images": [], "drawings": drawings}}]
    box = {ln["text"]: ln["bbox"] for ln in lines}
    figures = {}

    def fig(raw, kind="number"):
        fid = f"p1f{len(figures) + 1}"
        figures[fid] = {"id": fid, "raw": raw, "kind": kind, "value": raw if kind == "number" else None,
                        "source": {"page": 1, "bbox": box[raw]}, "method": "text_layer", "confidence": 1.0,
                        "status": "active", "section_id": "s1"}
        return fid
    f300, f345, fq1, fq2 = fig("300"), fig("345"), fig("Q1", "period"), fig("Q2", "period")
    t = lambda s: by_text[s]  # noqa: E731
    doc = {
        "schema_version": "2.0",
        "metadata": {"company": "Sample Co", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
                     "period_label": "FY2026", "currency": "INR", "reporting_unit": "crore",
                     "source_pdf": {"sha256": "3" * 64, "page_count": 1}, "extraction": {}, "version": 1},
        "pages": [{"page": 1, "width": 600, "height": 400, "decoration_ids": ["p1-d1"]}],
        "figures": figures,
        "sections": [{"id": "s1", "heading": [{"t": "Results"}], "heading_text": "Results", "slug": "results", "pages": [1],
                      "blocks": [
                          {"id": "s1b1", "type": "page_marker", "page": 1, "ids": [], "source": {"page": 1, "bbox": [0, 0, 600, 400]}},
                          {"id": "s1b2", "type": "chart", "chart_kind": "bar_vertical",
                           "title": {"runs": [{"t": "Revenue by quarter"}], "ids": [t("Revenue by quarter")]},
                           "categories": [{"name": "Q1", "runs": [{"f": fq1}], "ids": [t("Q1")]},
                                          {"name": "Q2", "runs": [{"f": fq2}], "ids": [t("Q2")]}],
                           "series": [],
                           "points": [{"category": 0, "series": None, "value": "300", "figure": f300, "source": "text_layer"},
                                      {"category": 1, "series": None, "value": "345", "figure": f345, "source": "text_layer"}],
                           "ids": [t("Revenue by quarter"), t("300"), t("345"), t("Q1"), t("Q2"), "p1-d2", "p1-d3"],
                           "source": {"page": 1, "bbox": [60, 30, 270, 285]}},
                          {"id": "s1b3", "type": "paragraph", "role": "label", "runs": [{"t": "Record high"}],
                           "ids": [t("Record high")], "source": {"page": 1, "bbox": box["Record high"]}},
                          {"id": "s1b4", "type": "paragraph", "role": "paragraph",
                           "runs": [{"t": "Costs rose sharply in the year as input prices went up."}],
                           "ids": [t("Costs rose sharply in the year"), t("as input prices went up.")],
                           "source": {"page": 1, "bbox": [250, 190, 420, 335]}},
                          {"id": "s1b5", "type": "paragraph", "role": "paragraph",
                           "runs": [{"t": "Revenue grew in the second quarter."}],
                           "ids": [t("Revenue grew in the second quarter.")], "source": {"page": 1, "bbox": box["Revenue grew in the second quarter."]}}]}],
    }
    files = site_v2.render_report_v2(doc, theme=THEME, pdf_bytes=pdf, pieces=pieces)
    page = files["fy2026/annual-report/index.html"].decode()
    return doc, files, page


def _svg(page: str) -> str:
    fig = re.search(r'<figure class="v2-unit v2-unit-chart" id="s1b2".*?</figure>', page, re.S).group()
    return re.search(r'<svg\b.*</svg>', fig, re.S).group()


def test_the_chart_is_cut_from_its_page_as_an_inline_svg_with_its_own_words_as_text(built):
    doc, files, page = built
    svg = _svg(page)
    root = ET.fromstring(svg)
    assert root.get("role") == "img" and root.get("width") == "100%" and root.get("viewBox")
    words = " ".join(t for t in root.itertext())
    for w in ("Revenue by quarter", "300", "345", "Q1", "Q2", "Record high"):
        assert w in words, w
    # another block's words in the area are taken out of the cut; the page's other text isn't in it
    assert "Costs rose" not in words and "input prices" not in words and "second quarter" not in words
    assert "base64" not in svg


def test_every_number_in_the_cut_is_its_figure(built):
    doc, files, page = built
    root = ET.fromstring(_svg(page))
    marked = {}
    for e in root.iter():
        if e.get("data-fig"):
            marked[e.get("data-fig")] = "".join(e.itertext())
    for fid, raw in marked.items():
        assert doc["figures"][fid]["raw"] == raw
    assert set(marked.values()) == {"300", "345", "Q1", "Q2"}
    title = root.find("{http://www.w3.org/2000/svg}title").text
    assert title == "Revenue by quarter"


def test_a_callout_inside_the_chart_is_shown_in_it_and_nowhere_else(built):
    doc, files, page = built
    assert page.count("Record high") == 1 and "Record high" in _svg(page)
    # the paragraph only partly in the chart's area stays a paragraph of its own, whole
    assert "<p>Costs rose sharply in the year as input prices went up.</p>" in page
    assert "<p>Revenue grew in the second quarter.</p>" in page
    # the chart's title is in the cut, not again as text of the page (its only other copies: the
    # cut's <title> and <desc>, the values table folded under it, the structured data, the page's
    # meta description and image alt texts)
    shown = re.sub(r"<details\b.*?</details>|<script\b.*?</script>|<title\b.*?</title>|<desc\b.*?</desc>|<meta\b[^>]*>"
                   r"|\salt=\"[^\"]*\"", "", page, flags=re.S)
    assert shown.count("Revenue by quarter") == 1 and "Revenue by quarter" in _svg(shown)


def test_the_page_ground_is_left_out_and_the_values_table_is_folded_under_the_cut(built):
    doc, files, page = built
    svg = _svg(page)
    assert 'fill="#ffffff"' not in svg
    fig = re.search(r'<figure class="v2-unit v2-unit-chart" id="s1b2".*?</figure>', page, re.S).group()
    assert '<details class="v2-data">' in fig and re.search(r"<td><data value=\"300\" data-fig=\"p1f1\">300</data></td>", fig)


def test_the_cut_page_passes_the_sites_page_checks(built):
    doc, files, page = built
    issues = validation.check_bundle(doc, files)
    assert not issues, [(i.message, i.actual) for i in issues[:8]]


def test_a_picture_chart_is_the_pdfs_own_picture():
    own = [cutouts.Piece("p1-i1", "image", (10, 10, 210, 160), {"file": "images/x9.png"})]
    clip = cutouts.area_of(own, (0, 0, 600, 400))
    assert cutouts.picture_of(own, clip) is own[0]
    own.append(cutouts.Piece("p1-t1", "text", (12, 2, 80, 9), {"text": "Title"}))
    assert cutouts.picture_of(own, cutouts.area_of(own, (0, 0, 600, 400))) is None


def test_the_text_layer_marks_a_figure_of_several_words_whole_and_leaves_out_numbers_that_are_no_figure():
    p = cutouts.Piece("p1-t1", "text", (10, 10, 80, 22), {"text": "Q2 FY25 and 3.5", "size": 10})
    layer, missed = cutouts.text_layer([p], (0, 0, 100, 100), [("f1", "Q2 FY25", (10, 10, 45, 22)), ("f2", "3.5", (60, 10, 80, 22))])
    assert '<tspan data-fig="f1">Q2 FY25</tspan>' in layer and '<tspan data-fig="f2">3.5</tspan>' in layer and missed == 0
    assert 'fill-opacity="0"' in layer
    layer, missed = cutouts.text_layer([cutouts.Piece("p1-t2", "text", (10, 30, 80, 42), {"text": "page 12 of"})], (0, 0, 100, 100), [])
    assert "12" not in layer and missed == 1
