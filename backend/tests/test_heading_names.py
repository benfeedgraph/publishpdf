"""Which line names a section:

  - a small line set over a heading in clearly larger type (a logo's tagline over a divider
    slide's name) is the subheading; the larger heading names the section;
  - a title bar's second line, set right under the title in its type but in a colour of its own,
    is the section's subheading (the page's title once, its second phrase under it).
"""

from __future__ import annotations

import pymupdf

from app.extraction.schema_builder import extract

META = {"company_name": "Acme Limited", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore"}
BODY = ("Revenue grew steadily across every business in the quarter while costs stayed flat "
        "and the company kept investing in new plants, brands and distribution for the years ahead.")


def _deck(divider) -> bytes:
    doc = pymupdf.open()
    for n in range(3):
        p = doc.new_page(width=960, height=540)
        if n == 1:
            divider(p)
            continue
        p.insert_text((40, 60), f"Business Review Part {n + 1}", fontname="hebo", fontsize=24)
        for k in range(8):
            p.insert_text((40, 130 + 24 * k), BODY[:90], fontname="helv", fontsize=10)
    return doc.tobytes()


def _sections(pdf: bytes, page: int) -> list[dict]:
    schema, _ = extract(pdf, META)
    return [s for s in schema["sections"] if s["source"]["page"] == page]


def test_a_small_line_over_a_larger_heading_is_its_subheading():
    def divider(p):
        p.insert_text((100, 180), "Lasting Worth", fontname="hebo", fontsize=12)     # the logo's tagline
        p.insert_text((75, 300), "Farm Business", fontname="hebo", fontsize=26)      # the divider's name
    secs = _sections(_deck(divider), 2)
    assert secs[0]["heading_text"] == "Farm Business"
    assert secs[0]["subheading_text"] == "Lasting Worth"


def test_a_heading_over_one_in_about_the_same_type_still_names_the_section():
    def divider(p):
        p.insert_text((100, 180), "Strategy Review", fontname="hebo", fontsize=20)
        p.insert_text((75, 300), "Farm Business", fontname="hebo", fontsize=22)      # not clearly larger
    secs = _sections(_deck(divider), 2)
    assert secs[0]["heading_text"] == "Strategy Review"
    assert secs[0]["subheading_text"] == "Farm Business"


def test_a_title_bars_second_line_in_a_colour_of_its_own_is_its_subheading():
    def slide(p, colour, size=20, font="hebo"):
        p.insert_text((20, 30), "Acme Today : Present in every sector", fontname="hebo", fontsize=20)
        p.insert_text((20, 54), "Farming, Making & Services", fontname=font, fontsize=size, color=colour)
        for k in range(6):
            p.insert_text((60, 120 + 30 * k), f"Leading maker number {k + 1} in the country", fontname="helv", fontsize=10)
    yellow = _sections(_deck(lambda p: slide(p, (1, 1, 0))), 2)
    assert yellow[0]["heading_text"] == "Acme Today : Present in every sector"
    assert yellow[0]["subheading_text"] == "Farming, Making & Services"
    # a coloured line in the page's own type under the title is the page's text, not the bar's
    body = _sections(_deck(lambda p: slide(p, (1, 0, 0), size=10, font="helv")), 2)
    assert body[0]["heading_text"] == "Acme Today : Present in every sector"
    assert not body[0].get("subheading_text")
