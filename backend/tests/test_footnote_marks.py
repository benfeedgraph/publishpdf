"""A note's mark set small and raised right after a word ("Transaction Perimeter¹", "Perimeter*") is a superscript on
the web page (elements._footnote_mark), never run into the word as "Perimeter1". A number set at the
text's own size, or a small digit on the line's baseline, stays as it is."""
from __future__ import annotations

import pymupdf

from app.render.elements import page_elements


def _page(raise_by: float = 4.0, mark_size: float = 7.0) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=960, height=540)
    page.insert_text((40, 60), "Proposed Demerger", fontsize=24)
    page.insert_text((40, 120), "Transaction Perimeter", fontsize=14)
    w = pymupdf.get_text_length("Transaction Perimeter", fontsize=14)
    # (a sign, not a digit: a digit needs a verified figure to be typed into the page at all)
    page.insert_text((40 + w + 0.5, 120 - raise_by), "*", fontsize=mark_size)
    return doc


def _html(doc) -> str:
    els = page_elements(doc[0], {"figures": {}, "sections": []}, 1)
    return " ".join(e.html for e in els if e.kind == "text")


def test_a_small_raised_mark_after_a_word_is_a_superscript():
    h = _html(_page())
    assert "Perimeter<sup>" in h and "</sup>" in h, h
    assert "Perimeter*" not in h


def test_a_digit_at_the_lines_size_or_on_its_baseline_is_no_mark():
    assert "<sup>" not in _html(_page(raise_by=0.0))
    assert "<sup>" not in _html(_page(mark_size=14.0))
