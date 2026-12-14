"""The colours a report's web page is built in, read from its PDF: the brand colour that leads is
one that reads as an accent on the page (links, buttons, the hero), never the pale tint the PDF
fills its table bands with over far more area (an annual report's lavender bands of its navy)."""

from __future__ import annotations

from collections import Counter

import pymupdf

from app.render import analyze
from app.render import theme as theming


def test_the_brand_navy_leads_not_the_pale_band_tint_of_it():
    # (ITC's Report and Accounts: its pale bands outweigh the navy it prints its brand in)
    counts = Counter({"#231F20": 1.31, "#DADCEB": 0.89, "#FFFFFF": 0.21, "#BCC0DA": 0.20,
                      "#02377C": 0.17, "#002E6E": 0.006, "#E62629": 0.00001})
    c = analyze.palette_from_counts(counts, background="#FFFFFF")
    assert c["primary"] == "#02377C"
    assert theming.contrast(c["primary"], "#FFFFFF") >= analyze.ACCENT_CONTRAST
    # (a red printed once is no second brand colour: a deeper shade of the navy is)
    assert c["secondary"] != "#E62629"
    assert theming.contrast(c["secondary"], "#FFFFFF") > theming.contrast(c["primary"], "#FFFFFF")


def test_a_second_brand_colour_drawn_often_is_kept():
    counts = Counter({"#1A4DB2": 0.5, "#0F8A5F": 0.2, "#DDE6F7": 2.0})
    c = analyze.palette_from_counts(counts)
    assert (c["primary"], c["secondary"]) == ("#1A4DB2", "#0F8A5F")


def test_only_pale_colours_still_give_a_palette():
    # (nothing reads as an accent: the strongest of the tints, the page's contrast fixes shade it)
    c = analyze.palette_from_counts(Counter({"#BCC0DA": 1.0, "#C4D8C0": 0.5}))
    assert c["primary"] == "#BCC0DA"


def test_a_pdf_with_pale_bands_and_a_navy_title_proposes_the_navy():
    doc = pymupdf.open()
    for _ in range(3):
        page = doc.new_page(width=600, height=800)
        for y in range(100, 700, 60):           # wide pale table bands, page after page
            page.draw_rect(pymupdf.Rect(40, y, 560, y + 30), color=None, fill=(0.87, 0.88, 0.94))
        page.draw_rect(pymupdf.Rect(40, 30, 300, 70), color=None, fill=(0.01, 0.22, 0.49))   # navy title bar
    c = analyze.analyze_pdf(doc.tobytes())["theme"]["colors"]
    assert theming.contrast(c["primary"], "#FFFFFF") >= analyze.ACCENT_CONTRAST, c
