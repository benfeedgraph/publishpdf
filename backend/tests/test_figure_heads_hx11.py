"""Round 11 (hx): a line holding a figure set larger than its words ("250+" before "factories
including", "… support 90 lakh sustainable livelihoods" with the figure and its unit set larger) is a
figure called out, never a section's heading (nor a hidden heading of a rebuilt page); the page's own
title keeps its heading, a figure picked out in it or not, and a heading set in one size, numbers and
all, still is one.
"""

from __future__ import annotations

import pymupdf

from app.extraction import layout
from app.extraction.pdf import Word


META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore"}
BODY = "The Company continued to invest behind its brands and its factories across the country."


def _line(page, x, y, parts):
    """Words set one after another on a line, each part in its own size: [(text, size), ...]."""
    for text, size in parts:
        page.insert_text((x, y), text, fontname="hebo", fontsize=size)
        x += pymupdf.get_text_length(text + " ", "hebo", size)


def _report() -> bytes:
    doc = pymupdf.open()
    for title in (["Creating Assets"], ["Revenue grew ", "+95%", " in Q3"]):
        page = doc.new_page(width=600, height=800)
        # the page's title at its top (on the second page, a figure picked out in it)
        _line(page, 50, 70, [(t, 30 if t.strip().startswith("+") else 22) for t in title])
        y = 110
        for _ in range(8):
            page.insert_text((50, y), BODY, fontname="helv", fontsize=9)
            y += 13
        # a callout: the figure set big, its words in bold beside it, then its text
        _line(page, 50, 260, [("250+", 22), ("factories including", 12)])
        for k in range(3):
            page.insert_text((50, 280 + 13 * k), BODY, fontname="helv", fontsize=9)
        # a heading in one size, its year and all
        _line(page, 50, 380, [("Highlights of 2026", 16)])
        for k in range(6):
            page.insert_text((50, 400 + 13 * k), BODY, fontname="helv", fontsize=9)
        # a tagline at the foot: its figure and unit set larger than the words before them
        _line(page, 50, 700, [("Our value chains support", 12), ("90 lakh livelihoods", 14)])
    return doc.tobytes()


def test_a_figure_set_larger_than_its_words_opens_no_section_but_a_title_keeps_its_heading():
    from app.extraction.schema_builder import extract
    try:
        schema, _ = extract(_report(), META, llm=None)
    except TypeError:
        schema, _ = extract(_report(), META)
    heads = [(x["source"]["page"], x.get("heading_text") or "") for x in schema["sections"]]
    assert not any("250+" in h or "factories" in h or "livelihoods" in h for _, h in heads), heads
    assert any(h.startswith("Highlights of 2026") for _, h in heads), heads
    # the page's own title keeps its heading, a figure picked out in it or not
    assert any(pg == 2 and "Revenue grew" in h for pg, h in heads), heads


def test_picked_figure_needs_type_sizes_of_the_text_layer():
    big = Word("250+", (0, 0, 40, 22), 1.0, 22.0, True, font="Helvetica-Bold")
    words = [big, Word("factories", (45, 10, 90, 22), 1.0, 12.0, True, font="Helvetica-Bold")]
    assert layout.picked_figure(words)
    # the figure and its unit set larger than the words before them ("support" 12pt, "90 lakh …" 14pt)
    assert layout.picked_figure([Word("support", (0, 0, 50, 12), 1.0, 12.0, True, font="H"),
                                 Word("90", (55, 0, 70, 14), 1.0, 14.0, True, font="H"),
                                 Word("lakh", (75, 0, 100, 14), 1.0, 14.0, True, font="H")])
    # one size throughout, numbers and all: no figure picked out ("Highlights 2026", "2. Strategy",
    # "FY2026 Highlights")
    for line in (("Highlights", "2026"), ("2.", "Strategy"), ("FY2026", "Highlights")):
        assert not layout.picked_figure([Word(t, (k * 70, 0, k * 70 + 60, 16), 1.0, 16.0, True, font="H")
                                         for k, t in enumerate(line)]), line
    # OCR words (no font): their sizes are glyph heights, never compared
    assert not layout.picked_figure([Word("250+", (0, 0, 40, 22), 1.0, 22.0), Word("factories", (45, 10, 90, 22), 1.0, 12.0)])
