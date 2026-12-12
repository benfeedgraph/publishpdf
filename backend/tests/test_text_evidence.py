"""A text check's item shows the spot: what the PDF prints there, and what the web page says."""

from __future__ import annotations

import pymupdf

from app import text_evidence as te

MSG = "Page 1: 1 of its 40 words aren't on the web page (e.g. “manufacturing”). Compare it with the PDF."


def _pdf() -> bytes:
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((50, 80), "Our manufacturing plants grew. We strengthened", fontsize=11)
    p.insert_text((50, 100), "its manu-", fontsize=11)
    p.insert_text((50, 120), "facturing base across India in the year.", fontsize=11)
    return doc.tobytes()


def test_the_words_an_item_names():
    assert te.quoted(MSG) == ["manufacturing"] and te.is_missing(MSG)
    dup = "Page 3: “Portfolios Developed for the Future” is on its web page 3 times, 1 in the PDF."
    assert te.quoted(dup) == ["Portfolios", "Developed", "for", "the", "Future"] and not te.is_missing(dup)


def test_the_copy_the_web_page_lacks_is_shown_with_what_the_web_page_has_there():
    web = "Our manufacturing plants grew. We strengthened its base across India in the year."
    got = te.evidence(_pdf(), 1, MSG, web)
    assert got["pdf"]["match"] == "manu- facturing"                     # split over two lines, found
    assert got["pdf"]["before"].endswith("We strengthened its")
    assert got["web"] == {"before": "Our manufacturing plants grew. We strengthened its", "at": "",
                          "after": "base across India in the year."}
    x0, y0, x1, y1 = got["pdf"]["bbox"]
    assert 85 < y0 < 100 < y1 < 125                                       # the two lines, not the first one


def test_a_word_the_web_page_has_wrong_is_shown_as_it_reads_there():
    web = "Our manufacturing plants grew. We strengthened its manufactring base across India in the year."
    got = te.evidence(_pdf(), 1, MSG, web)
    assert got["web"]["at"] == "manufactring"


def test_without_the_web_page_the_pdf_side_is_still_shown():
    got = te.evidence(_pdf(), 1, MSG, None)
    assert got["pdf"]["match"] == "manufacturing" and got["web"] is None
    near = te.evidence(_pdf(), 1, MSG, None, near=[45, 85, 300, 125])
    assert near["pdf"]["match"] == "manu- facturing"
