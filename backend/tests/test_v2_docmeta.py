"""A report is named, dated and addressed by what its PDF prints (app/v2/docmeta.py), and a title
printed over two lines is one title, never cut mid-phrase (assemble._alike)."""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf

from app.extraction.detect import stated
from app.render import site, site_v2
from app.render import theme as theming
from app.v2 import docmeta
from app.v2.assemble import assemble, mid_phrase

META = {"company": "Demo", "currency": "INR", "reporting_unit": "₹ crore", "report_type": "investor_presentation",
        "fiscal_year": 2027, "fiscal_year_label": "FY27", "period": "q1", "period_label": "Q1 FY27"}


# ------------------------------------------------------------------ a title is not cut mid-phrase


def test_a_line_ending_where_its_phrase_cannot_is_mid_phrase():
    assert mid_phrase("Announcing Strategic Acquisition of")
    assert mid_phrase("Paperboards, Paper &")
    assert mid_phrase("Growth –")
    assert not mid_phrase("Announcing Strategic Acquisition of Mother Sparsh Baby Care Pvt. Ltd.")
    assert not mid_phrase("Global growth moderating")          # sentence case: can't be told, taken as it is
    assert not mid_phrase("Strong growth across segments")
    assert not mid_phrase("KEY RATIOS FOR ITC LTD (STANDALONE)")
    assert not mid_phrase("Wide Range of Ayurvedic & Natural Based Products")
    assert not mid_phrase("")


def _cover(first: str, second: str) -> tuple[dict, dict]:
    pieces = [{"id": "p1-t1", "text": first, "bbox": [50, 260, 400, 290], "size": 24, "bold": True},
              {"id": "p1-t2", "text": second, "bbox": [50, 300, 400, 330], "size": 20, "bold": False}]
    return ({"page": 1, "width": 960, "height": 540, "text": pieces, "images": [], "drawings": []},
            {"page": 1, "page_title": f"{first} {second}", "title_ids": ["p1-t1", "p1-t2"], "page_role": "cover",
             "blocks": [{"type": "heading", "level": 1, "ids": ["p1-t1", "p1-t2"]}]})


def _assemble(pages: list[tuple[dict, dict]], meta: dict = META) -> dict:
    return assemble([p for p, _ in pages], [lb for _, lb in pages], dict(meta))


def test_a_title_printed_over_two_lines_in_two_types_is_one_title():
    doc = _assemble([_cover("Announcing Strategic Acquisition of", "Mother Sparsh Baby Care Pvt. Ltd.")])
    assert doc["sections"][0]["heading_text"] == "Announcing Strategic Acquisition of Mother Sparsh Baby Care Pvt. Ltd."
    assert doc["pages"][0]["title_source"] == "model"
    assert not [b for b in doc["sections"][0]["blocks"] if b["type"] == "heading"]     # no second heading


def test_a_tagline_in_another_type_under_a_whole_title_is_still_its_own_heading():
    doc = _assemble([_cover("Creating Enduring Value", "Focus on FMCG Business")])
    assert doc["sections"][0]["heading_text"] == "Creating Enduring Value"
    assert doc["pages"][0]["title_source"] == "trimmed"


# ------------------------------------------------------------------ what the title words state


def test_only_what_the_words_state_outright():
    said = stated("Q2 FY27 Results 2nd November, 2026", 4)
    assert ("q2", 2027) in said["periods"] and 2027 in said["years"] and "quarterly_results" in said["types"]
    said = stated("Statement of Unaudited Consolidated Financial Results for the Quarter and Six Months ended "
                  "30th September, 2026", 4)
    assert {("q2", 2027), ("h1", 2027)} <= said["periods"]
    said = stated("REPORT AND ACCOUNTS 2026", 4)
    assert ("fy", 2026) in said["periods"] and "annual_report" in said["types"]
    said = stated("HINDALCO EarningsPresentation / Q2 FY26", 4)          # words run together are read apart
    assert ("q2", 2026) in said["periods"] and "investor_presentation" in said["types"]
    # the day a deck was presented, and a bare year, state no period or year
    said = stated("Creating Enduring Value Morgan Stanley Investor Conference 9th June, 2021", 4)
    assert not said["periods"] and not said["years"] and not said["types"]
    assert not stated("KEY RATIOS FOR ITC LTD (STANDALONE) Year ending March 2009 2016 2021", 4)["years"]


# ------------------------------------------------------------------ names and addresses


def _m(year: bool = False, period: bool = False, kind: bool = False, **more) -> dict:
    return {**META, "printed": {"year": year, "period": period, "kind": kind}, **more}


def test_a_report_whose_pdf_states_its_period_and_kind_is_named_and_addressed_as_before():
    m = _m(year=True, period=True, kind=True)
    assert docmeta.site_path(m) == "/fy2027/q1/investor-presentation/"
    assert docmeta.name(m) == "Q1 FY27 Investor Presentation"
    assert docmeta.listing_labels(m) == ("Q1 FY27", "investor presentation")
    old = dict(META)                                     # a document built before: as it always was
    assert site.report_base_path(old) == "/fy2027/q1/investor-presentation/" and docmeta.name(old) == "Q1 FY27 Investor Presentation"


def test_a_period_and_kind_the_pdf_does_not_state_are_left_out_for_its_own_title():
    m = _m(title="Announcing Strategic Acquisition of Mother Sparsh Baby Care Pvt. Ltd.")
    assert docmeta.site_path(m) == "/announcing-strategic-acquisition-of-mother-sparsh-baby-care-pvt-ltd/"
    assert docmeta.name(m) == m["title"]
    assert (docmeta.period_shown(m), docmeta.kind_shown(m, site.REPORT_TYPE_TITLE)) == ("", "")
    m = _m(year=True, period=True, title="2026年３月期第２四半期決算")        # no Latin letters to spell it with
    assert docmeta.site_path(m) == "/fy2027/q1/" and docmeta.period_shown(m) == "Q1 FY27"
    assert docmeta.site_path(_m()) == "/report/"
    m = _m(year=True, title="Ten Years at a Glance")
    assert docmeta.site_path(m) == "/fy2027/ten-years-at-a-glance/" and docmeta.period_shown(m) == "FY27"
    # two decks of one title, each dated on its cover, keep two addresses
    m = _m(title="Creating Enduring Value", dated="2021-02-22")
    assert docmeta.site_path(m) == "/creating-enduring-value-2021-02-22/"
    assert stated("Kotak Securities Investor Conference 22nd February, 2021", 4)["dates"] == ["2021-02-22"]


# ------------------------------------------------------------------ deciding from a PDF


def _pdf(pages: list[list[tuple[float, str]]]) -> bytes:
    doc = pymupdf.open()
    for lines in pages:
        pg = doc.new_page(width=960, height=540)
        for y, t in lines:
            pg.insert_text((50, y), t, fontsize=14)
    return doc.tobytes()


def _content(n: int, title: str, body: str) -> tuple[dict, dict]:
    pieces = [{"id": f"p{n}-t1", "text": title, "bbox": [50, 30, 500, 50], "size": 20, "bold": True},
              {"id": f"p{n}-t2", "text": body, "bbox": [50, 200, 700, 214], "size": 12}]
    return ({"page": n, "width": 960, "height": 540, "text": pieces, "images": [], "drawings": []},
            {"page": n, "page_title": title, "title_ids": [f"p{n}-t1"], "page_role": "content",
             "blocks": [{"type": "heading", "level": 1, "ids": [f"p{n}-t1"]}, {"type": "paragraph", "ids": [f"p{n}-t2"]}]})


def test_a_quarter_named_in_the_body_is_not_the_documents_period():
    first, second = "Announcing Strategic Acquisition of", "Mother Sparsh Baby Care Pvt. Ltd."
    body = "Investment of appx. Rs. 81 cr. in two tranches by Q1FY27"
    pages = [_cover(first, second), _content(2, "Transaction Structure", body)]
    pdf = _pdf([[(280, first), (320, second)], [(45, "Transaction Structure"), (210, body)]])
    doc = _assemble(pages)
    got = docmeta.decide(doc, pdf)
    assert got["printed"] == {"year": False, "period": False, "kind": False}
    assert got["title"] == f"{first} {second}"
    assert got["site_path"] == "/announcing-strategic-acquisition-of-mother-sparsh-baby-care-pvt-ltd/"


def test_a_year_in_a_first_pages_note_does_not_date_the_document():
    title, note = "KEY RATIOS FOR ITC LTD (STANDALONE)", "Under Ind AS (adopted from FY 2016-17), dividend"
    page = _content(1, title, note)
    pdf = _pdf([[(45, title), (520, note)]])
    doc = _assemble([page], {**META, "fiscal_year": 2016, "fiscal_year_label": "FY2016", "period": "q2",
                             "period_label": "Q2 FY2016"})
    got = docmeta.decide(doc, pdf)
    assert got["printed"] == {"year": False, "period": False, "kind": False}
    assert got["site_path"] == "/key-ratios-for-itc-ltd-standalone/"


def test_a_cover_that_states_its_period_and_kind_keeps_the_address_it_had():
    first, second = "Q1 FY27 Results", "31st July, 2026"
    page = _cover(first, second)
    page[1].update(page_title=first, title_ids=["p1-t1"])
    page[1]["blocks"] = [{"type": "heading", "level": 1, "ids": ["p1-t1"]}, {"type": "paragraph", "ids": ["p1-t2"]}]
    pdf = _pdf([[(280, first), (320, second)]])
    doc = _assemble([page], {**META, "report_type": "quarterly_results"})
    got = docmeta.decide(doc, pdf)
    assert got["printed"] == {"year": True, "period": True, "kind": True}
    assert got["site_path"] == "/fy2027/q1/results/"


# ------------------------------------------------------------------ the web page


FIX = Path(__file__).parent / "fixtures" / "v2"


def test_the_web_page_names_the_report_by_its_own_title_when_the_pdf_states_no_period():
    doc = json.loads((FIX / "deck.json").read_text())
    m = doc["metadata"]
    m.update(printed={"year": False, "period": False, "kind": False}, title="Proposed Demerger of Hotels Business")
    m["site_path"] = docmeta.site_path(m)
    files = site_v2.render_report_v2(doc, theme=theming.validate({}))
    home = files["proposed-demerger-of-hotels-business/index.html"].decode()
    assert "<title>Proposed Demerger of Hotels Business · " in home
    hero = home.split('<header class="web-hero">')[1].split("</header>")[0]
    assert m["period_label"] not in hero and "Investor Presentation" not in hero
    assert "web-hero-kind" not in hero
    md = files["proposed-demerger-of-hotels-business/report.md"].decode()
    assert md.splitlines()[0].endswith(": Proposed Demerger of Hotels Business")
