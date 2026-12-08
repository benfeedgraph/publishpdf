"""The hero names the report by its entered period and kind only where page 1 prints them, end to
end through extraction and the web edition's render (site.label_printed). Kept apart from
test_page_titles_hd10.py: a full render there changes what a later painted-over-text test sees."""
import re

import pymupdf

from app.extraction.schema_builder import extract
from app.render import site
from app.render import theme as theming


def test_a_release_whose_page_prints_no_period_label_has_none_in_its_page_body():
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((40, 60), "ITC Limited", fontsize=11)
    page.insert_text((40, 90), "Financial Results for the Quarter ended 30th June, 2026", fontsize=11)
    for k in range(12):
        page.insert_text((40, 130 + 18 * k), f"Revenue of the business grew in the quarter under review, line {k + 1}.", fontsize=10)
    pdf = doc.tobytes()
    full = {"company_name": "ITC Limited", "report_type": "quarterly_results", "fiscal_year": 2027, "period": "q1",
            "currency": "INR", "reporting_unit": "crore", "fiscal_year_label": "FY27", "filename": "r.pdf"}
    schema, _ = extract(pdf, full)
    files = site.render_report(schema, theme=theming.validate({}), disclaimer=None, pdf_bytes=pdf)
    home = next(d.decode() for n, d in files.items() if n.endswith("index.html") and "web-hero" in d.decode())
    hero = re.search(r'<header class="web-hero".*?</header>', home, re.S).group(0)
    assert "FY27" not in re.sub(r"<[^>]+>", " ", hero) and "<h1" in hero
    # the document's title still names the report
    assert "FY27" in re.search(r"<title>(.*?)</title>", home, re.S).group(1)


def test_a_first_page_headed_by_the_company_name_shows_it_once():
    # a one-page statement headed "ITC Limited" over its table: the hero's name is for screen
    # readers only, so the page never shows the same title twice
    from app.render.site import company_heads_page
    sections = [{"heading": [{"t": "ITC Limited"}], "heading_text": "ITC Limited", "source": {"page": 1}},
                {"heading": [{"t": "Balance Sheet"}], "heading_text": "Balance Sheet", "source": {"page": 1}}]
    assert company_heads_page(sections, None, {"company": "ITC Limited"})
    assert not company_heads_page(sections, None, {"company": "Acme Ltd"})
    assert not company_heads_page([dict(sections[0], source={"page": 2})], None, {"company": "ITC Limited"})


def test_a_first_page_printing_the_company_name_shows_it_once():
    # "ITC Limited" printed as a line over the statement (not a heading of its own)
    from app.render.site import company_heads_page
    assert company_heads_page([], None, {"company": "ITC Limited"}, "itc limited standalone balance sheet as at")
    assert not company_heads_page([], None, {"company": "ITC Limited"}, "standalone balance sheet as at")
    assert not company_heads_page([], None, {"company": "ITC"}, "itcportal com")      # whole words only
