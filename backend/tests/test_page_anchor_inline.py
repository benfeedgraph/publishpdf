"""A sentence the PDF carries over a page break is one paragraph on the web page, and the next
page's anchor sits inside it where that page's words start: "#pN" lands on them, and each page's
words stay under its own anchor (none shown under the page before)."""

from __future__ import annotations

import re

import pymupdf

from app.extraction.schema_builder import extract
from app.render import site, story, theme as theming

META = {"company_name": "Acme Ltd", "report_type": "quarterly_results", "fiscal_year": 2027,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore"}
LINE = "The Company continued to invest behind its brands and distribution network during the quarter"


def test_the_join_marks_where_the_next_pages_words_start():
    a = {"id": "b1", "type": "paragraph", "runs": [{"t": "In addition, the"}], "source": {"page": 5}}
    b = {"id": "b2", "type": "paragraph", "runs": [{"t": "Company achieved a score."}], "source": {"page": 6}}
    (joined,) = story._join_across_pages([a, b])
    assert {"t": "", "pa": 6} in joined["runs"]
    assert story.inline_anchors({"s5": [joined]}) == {6: "s5"}
    assert story.inline_anchors({"s5": [joined]}, hidden={"s5"}) == {}


def test_a_link_in_the_joined_paragraph_keeps_the_mark():
    runs = [{"t": "is available at: "}, {"t": "", "pa": 6}, {"t": "https://example.com/report.pdf"}]
    out = story.linkify(runs, {})
    assert {"t": "", "pa": 6} in out and any(r.get("a") == "https://example.com/report.pdf" for r in out)


def _carried_pdf() -> bytes:
    doc = pymupdf.open()
    for n in range(1, 4):
        p = doc.new_page()
        y = 80
        for k in range(14):
            p.insert_text((72, y), f"{LINE} number {chr(97 + k)} of page {chr(96 + n)}.", fontname="helv", fontsize=10)
            y += 14
        if n == 2:
            p.insert_text((72, y), "The Company has also been included in the", fontname="helv", fontsize=10)
        if n == 3:
            p.insert_text((72, 60), "Dow Jones index as a sustainability leader in the industry.", fontname="helv", fontsize=10)
        p.insert_text((300, 800), str(n), fontname="helv", fontsize=9)
    return doc.tobytes()


def test_the_next_pages_anchor_sits_where_its_words_start_and_only_once():
    pdf = _carried_pdf()
    schema, _ = extract(pdf, META)
    files = site.render_report(schema, theme=theming.validate({}), disclaimer="d", pdf_bytes=pdf)
    html = "".join(d.decode() for k, d in files.items() if k.endswith("index.html") and "archive" not in k)
    pages = [k for k in files if k.endswith("index.html")]
    for k in pages:
        h = files[k].decode()
        assert h.count('id="p3"') <= 1                            # never twice on one web page
    m = re.search(r'included in the\s*<span class="pa" id="p3"></span>\s*Dow Jones', html)
    assert m, "the p3 anchor is set inside the joined sentence, before page 3's words"
