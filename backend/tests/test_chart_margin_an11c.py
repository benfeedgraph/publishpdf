"""The margin a drawn mark takes round itself (for a chart's values, axis and name) stops at a passage
of the page's text that it only reaches into: a block of two lines or more whose lines run across
the whole margin and past it on both sides (the annual report's intro over the 24 Mantra logo and
the paragraph under it). The logo's cut-out no longer shows a slice of those lines. A chart's own
title, set within the chart's width, stays in its margin."""
from __future__ import annotations

import pymupdf

from app.extraction import pdf

GREENS = [(0.2, 0.5, 0.2), (0.3, 0.6, 0.2), (0.1, 0.4, 0.3)]


def _logo(page: pymupdf.Page, x: float, y: float) -> None:
    for k, c in enumerate(GREENS):                  # three filled marks: a drawn logo
        page.draw_rect(pymupdf.Rect(x + 14 * k, y, x + 14 * k + 12, y + 40), color=None, fill=c)


def _passage(page: pymupdf.Page, box: tuple, lines: list[str]) -> None:
    """One block of text (one text object: the text layer reads it as one block of lines)."""
    assert page.insert_textbox(pymupdf.Rect(*box), "\n".join(lines), fontname="helv", fontsize=9) >= 0


def test_margin_stops_at_passages_running_past_it():
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    _passage(p, (46, 150, 520, 178), ["ITC is growing its brands portfolio by augmenting capabilities through",
                                      "acquisitions to service consumer needs and address white spaces."])
    _logo(p, 80, 190)
    _passage(p, (46, 244, 340, 284), ["The range comprises certified organic products grown",
                                      "without synthetic pesticides or chemicals, while promoting",
                                      "farming across Indian and global markets."])
    regions = pdf._chart_regions(p)
    assert len(regions) == 1
    r = regions[0]
    assert r[1] >= 170 and r[3] <= 245, r          # neither passage's lines inside the logo's region


def test_chart_title_within_its_width_stays():
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    _passage(p, (82, 156, 126, 189), ["Revenue", "segment"])   # a two-line title over the marks, within their width
    _logo(p, 80, 190)
    r = pdf._chart_regions(p)[0]
    assert r[1] <= 162, r
