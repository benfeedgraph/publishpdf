"""A slide deck's title bar often prints the company's own name on the left and the page's subject
beside it ("ITC Group" | "Contributing to all sectors of the economy"). The company's name is not
the page's name: the phrase beside it is, in text and on a picture alike, and the name stays as the
section's subheading. Decided from the company name given for the report, never from a word list."""

from __future__ import annotations

import pymupdf

from app.extraction import page_titles, schema_builder
from app.extraction.layout import ChartEl, TextEl
from app.extraction.pdf import Word


def test_the_companys_name_with_its_legal_form_or_one_word_more_is_the_company():
    is_co = page_titles.is_the_company
    assert is_co("ITC", "ITC") and is_co("ITC Group", "ITC") and is_co("ITC Limited", "ITC Ltd")
    assert is_co("ACME CORP", "Acme Corp.") and is_co("Acme", "Acme Industries Limited") is False  # name is longer
    # a business or topic of its own, with more words after the name, stays a title
    assert not is_co("ITC Paperboards, Paper & Packaging Segment", "ITC")
    assert not is_co("Transaction Structure", "ITC") and not is_co("ITC Group", "") and not is_co("ITC", None)


def test_a_tagline_set_in_another_colour_on_its_second_line_is_its_own_phrase():
    a = [Word(t, (500 + 60 * i, 20, 555 + 60 * i, 38), 1.0, 16.0, style=(True, False, 0xFFFFFF))
         for i, t in enumerate("Contributing to all sectors".split())]
    b = [Word(t, (520 + 80 * i, 42, 590 + 80 * i, 60), 1.0, 16.0, style=(True, False, 0xFFFF00))
         for i, t in enumerate("Agriculture, Manufacturing".split())]
    head, rest = page_titles.first_phrase(TextEl("paragraph", [a, b], 16.0))
    assert " ".join(w.text for w in head.words) == "Contributing to all sectors"
    assert [" ".join(w.text for w in e.words) for e in rest] == ["Agriculture, Manufacturing"]
    same = TextEl("paragraph", [a, [Word(w.text, w.bbox, 1.0, 16.0, style=a[0].style) for w in b]], 16.0)
    assert page_titles.first_phrase(same) == (same, [])          # one phrase over two lines


def test_a_title_bar_on_a_picture_takes_the_phrase_beside_the_companys_name():
    name = [Word("ITC", (28, 30, 70, 54), 1.0, 22.0), Word("Group", (75, 30, 140, 54), 1.0, 22.0)]
    tag1 = [Word(t, (400 + 70 * i, 28, 460 + 70 * i, 46), 1.0, 16.0) for i, t in enumerate("Contributing to every sector".split())]
    tag2 = [Word(t, (430 + 90 * i, 50, 510 + 90 * i, 68), 1.0, 16.0) for i, t in enumerate("Agriculture, Services".split())]
    below = [Word(t, (30 + 70 * i, 120, 90 + 70 * i, 136), 1.0, 14.0) for i, t in enumerate("Leading FMCG Marketer".split())]
    chart = ChartEl((0, 0, 960, 160), False, [], name + tag1 + tag2 + below)
    beside = page_titles.picture_taglines([chart], name)
    assert [" ".join(w.text for w in ln) for ln in beside] == ["Contributing to every sector", "Agriculture, Services"]


def _deck(left: str, right: str) -> bytes:
    """Three slides with a title bar: the company's name (or a topic) left, a tagline right."""
    doc = pymupdf.open()
    for k in range(3):
        page = doc.new_page(width=960, height=540)
        page.draw_rect(pymupdf.Rect(0, 0, 960, 60), color=None, fill=(0.05, 0.1, 0.3))
        page.insert_text((24, 42), left if k == 1 else f"Topic number {k + 1}", fontsize=24, fontname="hebo", color=(1, 1, 1))
        page.insert_text((520, 38), right if k == 1 else f"Tagline {k + 1}", fontsize=18, fontname="hebo", color=(1, 1, 0))
        page.insert_text((40, 140), f"Body text of slide {k + 1} goes on with several words of its own here.", fontsize=12)
        page.insert_text((40, 170), "More running text below it, as a slide sets its points out.", fontsize=12)
    return doc.tobytes()


META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore"}


def test_a_text_title_bar_naming_the_company_is_named_by_its_tagline():
    schema, _ = schema_builder.extract(_deck("Acme", "Responsible Growth for All"), META)
    page2 = [s for s in schema["sections"] if s["source"]["page"] == 2 and s.get("heading_text")][0]
    assert page2["heading_text"] == "Responsible Growth for All"
    assert page2.get("subheading_text") == "Acme"                    # the name stays on the page


def test_a_title_that_only_starts_with_the_companys_name_stays_the_title():
    schema, _ = schema_builder.extract(_deck("Acme Paper and Packaging Business", "Strong Recovery"), META)
    page2 = [s for s in schema["sections"] if s["source"]["page"] == 2 and s.get("heading_text")][0]
    assert page2["heading_text"] == "Acme Paper and Packaging Business"


def _statement(under_bold: bool) -> bytes:
    """A financial statement page: a letterhead with the company's name, the statement's own name
    in bold under it, then running text."""
    doc = pymupdf.open()
    for k in range(2):
        page = doc.new_page(width=595, height=842)
        page.insert_text((250, 60), "ACME LIMITED", fontsize=16, fontname="hebo")
        page.insert_text((140, 80), f"Statement of {'Standalone' if k == 0 else 'Consolidated'} Results for the Quarter",
                         fontsize=10, fontname="hebo" if under_bold else "helv")
        for i in range(8):
            page.insert_text((60, 130 + 16 * i), f"Line {i + 1} of the statement's running text, in body type here.", fontsize=9)
    return doc.tobytes()


def test_a_letterhead_naming_the_company_yields_to_the_statements_name_under_it():
    schema, _ = schema_builder.extract(_statement(True), META)
    first = [s for s in schema["sections"] if s["source"]["page"] == 1 and s.get("heading_text")][0]
    assert first["heading_text"] == "Statement of Standalone Results for the Quarter"
    assert first.get("subheading_text") == "ACME LIMITED"


def test_running_text_under_a_letterhead_never_becomes_the_title():
    schema, _ = schema_builder.extract(_statement(False), META)
    first = [s for s in schema["sections"] if s["source"]["page"] == 1 and s.get("heading_text")][0]
    assert not first["heading_text"].startswith("Line 1")
