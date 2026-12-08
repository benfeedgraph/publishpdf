"""A report is named and addressed by what its PDF prints (app/v2/docmeta.py): its own printed title,
and the period it prints; its kind is never claimed from its words. A title printed over two lines
is one title, never cut mid-phrase (assemble._alike)."""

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
    assert ("q2", 2027) in said["periods"] and 2027 in said["years"]
    assert set(said) == {"periods", "years", "spans"}             # no kind is read from words
    said = stated("Statement of Unaudited Consolidated Financial Results for the Quarter and Six Months ended "
                  "30th September, 2026", 4)
    assert {("q2", 2027), ("h1", 2027)} <= said["periods"]
    assert ("fy", 2026) in stated("REPORT AND ACCOUNTS 2026", 4)["periods"]
    assert ("q2", 2026) in stated("HINDALCO EarningsPresentation / Q2 FY26", 4)["periods"]
    # the day a deck was presented, and a bare year, state no period or year
    said = stated("Creating Enduring Value Morgan Stanley Investor Conference 9th June, 2021", 4)
    assert not said["periods"] and not said["years"]
    assert not stated("KEY RATIOS FOR ITC LTD (STANDALONE) Year ending March 2009 2016 2021", 4)["years"]


# ------------------------------------------------------------------ names and addresses


def _m(year: bool = False, period: bool = False, in_title: bool = False, **more) -> dict:
    return {**META, "printed": {"year": year, "period": period, "in_title": in_title}, **more}


def test_a_report_is_named_by_its_printed_title_and_the_period_it_prints():
    m = _m(year=True, period=True, in_title=True, title="Q1 FY27 Results")
    assert docmeta.site_path(m) == "/fy2027/q1/results/"          # the period the path says, once
    assert docmeta.name(m) == "Q1 FY27 Results"
    assert docmeta.period_extra(m) == ""                         # the title says it already
    assert docmeta.listing_labels(m) == ("", "Q1 FY27 Results")
    assert docmeta.kind_shown(m, site.REPORT_TYPE_TITLE) == ""    # the kind entered is never claimed
    m = _m(year=True, period=True, title="Ten Years at a Glance")        # a title that doesn't say it
    assert docmeta.period_extra(m) == "Q1 FY27" and docmeta.name(m) == m["title"]
    old = dict(META)                                     # a document built before: as it always was
    assert site.report_base_path(old) == "/fy2027/q1/investor-presentation/" and docmeta.name(old) == "Q1 FY27 Investor Presentation"


def test_an_address_says_its_period_once_and_never_stops_mid_phrase():
    m = _m(year=True, period=True, in_title=True, currency="INR",
           title="Statement of Unaudited Consolidated Financial Results for the Quarter ended 30th June, 2026")
    assert docmeta.site_path(m, 4) == "/fy2027/q1/statement-of-unaudited-consolidated-financial-results/"
    m = _m(year=True, period=True, in_title=True, title="RESULTS UPDATE & FAQ Q1 FY27")
    assert docmeta.site_path(m) == "/fy2027/q1/results-update-and-faq/"
    m = _m(year=True, period=True, in_title=True, title="Q1 FY27")      # nothing left but the period
    assert docmeta.site_path(m) == "/fy2027/q1/"
    m = _m(year=True, period=True, title="Q2 FY26 Results")             # another period: kept in the title
    assert docmeta.site_path(m) == "/fy2027/q1/q2-fy26-results/"
    # a long title is cut after a whole word, back to where its phrase ends, never on a joining word
    long = ("Creating Multiple Drivers of Growth through Responsible Competitiveness and Sustainable Value "
            "Creation for All Stakeholders")
    slug = docmeta.title_slug(long)
    assert len(slug) <= docmeta.TITLE_SLUG_MAX and not slug.endswith(("-and", "-for", "-of", "-through"))
    assert docmeta.title_slug("Business Responsibility and Sustainability Report: Principle-wise Performance "
                              "Disclosures for Employees and Workers") == "business-responsibility-and-sustainability-report"


def test_a_period_the_pdf_does_not_state_is_left_out_for_its_own_title():
    m = _m(title="Announcing Strategic Acquisition of Mother Sparsh Baby Care Pvt. Ltd.")
    assert docmeta.site_path(m) == "/announcing-strategic-acquisition-of-mother-sparsh-baby-care-pvt-ltd/"
    assert docmeta.name(m) == m["title"]
    assert (docmeta.period_shown(m), docmeta.period_extra(m)) == ("", "")
    m = _m(year=True, period=True, title="2026年３月期第２四半期決算")        # no Latin letters to spell it with
    assert docmeta.site_path(m) == "/fy2027/q1/" and docmeta.period_extra(m) == "Q1 FY27"
    assert docmeta.site_path(_m()) == "/report/"
    m = _m(year=True, title="Ten Years at a Glance")
    assert docmeta.site_path(m) == "/fy2027/ten-years-at-a-glance/" and docmeta.period_shown(m) == "FY27"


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
    assert got["printed"] == {"year": False, "period": False, "in_title": False}
    assert got["title"] == f"{first} {second}"
    assert got["site_path"] == "/announcing-strategic-acquisition-of-mother-sparsh-baby-care-pvt-ltd/"


def test_a_year_in_a_first_pages_note_does_not_date_the_document():
    title, note = "KEY RATIOS FOR ITC LTD (STANDALONE)", "Under Ind AS (adopted from FY 2016-17), dividend"
    page = _content(1, title, note)
    pdf = _pdf([[(45, title), (520, note)]])
    doc = _assemble([page], {**META, "fiscal_year": 2016, "fiscal_year_label": "FY2016", "period": "q2",
                             "period_label": "Q2 FY2016"})
    got = docmeta.decide(doc, pdf)
    assert got["printed"] == {"year": False, "period": False, "in_title": False}
    assert got["site_path"] == "/key-ratios-for-itc-ltd-standalone/"


def test_a_cover_that_prints_its_period_is_addressed_by_it_and_its_title():
    first, second = "Q1 FY27 Results", "31st July, 2026"
    page = _cover(first, second)
    page[1].update(page_title=first, title_ids=["p1-t1"])
    page[1]["blocks"] = [{"type": "heading", "level": 1, "ids": ["p1-t1"]}, {"type": "paragraph", "ids": ["p1-t2"]}]
    pdf = _pdf([[(280, first), (320, second)]])
    doc = _assemble([page], {**META, "report_type": "quarterly_results"})
    got = docmeta.decide(doc, pdf)
    assert got["printed"] == {"year": True, "period": True, "in_title": True}
    assert got["title"] == first and got["site_path"] == "/fy2027/q1/results/"


def test_a_cover_title_that_is_the_companys_short_name_is_not_the_documents_title():
    first, second = "HINDALCO", "Earnings Presentation / Q2 FY26"
    page = _cover(first, second)
    page[1].update(page_title=first, title_ids=["p1-t1"])
    page[1]["blocks"] = [{"type": "heading", "level": 1, "ids": ["p1-t1"]}, {"type": "heading", "level": 2, "ids": ["p1-t2"]}]
    pdf = _pdf([[(280, first), (320, second)]])
    doc = _assemble([page], {**META, "company": "Hindalco Industries Limited", "fiscal_year": 2026,
                             "fiscal_year_label": "FY26", "period": "q2", "period_label": "Q2 FY26"})
    got = docmeta.decide(doc, pdf)
    assert got["title"] == second
    assert got["printed"] == {"year": True, "period": True, "in_title": True}
    assert got["site_path"] == "/fy2026/q2/earnings-presentation/"


# ------------------------------------------------------------------ the web page


FIX = Path(__file__).parent / "fixtures" / "v2"


def test_the_web_page_names_the_report_by_its_own_title_when_the_pdf_states_no_period():
    doc = json.loads((FIX / "deck.json").read_text())
    m = doc["metadata"]
    m.update(printed={"year": False, "period": False, "in_title": False}, title="Proposed Demerger of Hotels Business")
    m["site_path"] = docmeta.site_path(m)
    files = site_v2.render_report_v2(doc, theme=theming.validate({}))
    home = files["proposed-demerger-of-hotels-business/index.html"].decode()
    assert "<title>Proposed Demerger of Hotels Business · " in home
    hero = home.split('<header class="web-hero">')[1].split("</header>")[0]
    assert m["period_label"] not in hero and "Investor Presentation" not in hero
    assert "web-hero-kind" not in hero
    md = files["proposed-demerger-of-hotels-business/report.md"].decode()
    assert md.splitlines()[0].endswith(": Proposed Demerger of Hotels Business")


# ------------------------------------------------------------------ the title on the page, checked and shown once


def _shown(doc: dict) -> dict:
    """The document as validate_v2 hands it to the web page check."""
    from app.v2.verify import v1_view
    pages = [{"method": "text_layer", **p} for p in doc.get("pages") or []]     # (a fixture's pages say no method)
    return {**v1_view({**doc, "pages": pages}, {}), "metadata": doc["metadata"], "figures": doc["figures"]}


def _named(doc: dict, title: str, **printed) -> dict:
    m = doc["metadata"]
    m.update(printed={"year": True, "period": True, "in_title": True, **printed}, title=title)
    m["site_path"] = docmeta.site_path(m, 4)
    return doc


def _visible(html: str) -> str:
    import re
    body = re.sub(r"<(script|style|title)\b.*?</\1>", " ", html, flags=re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", body).split())


def test_the_numbers_of_the_printed_title_the_hero_shows_are_known_text_and_nothing_else_is():
    from app.v2 import build as v2build
    title = "Standalone Balance Sheet as at 31st March, 2026"
    doc = _named(json.loads((FIX / "statements.json").read_text()), title)
    files = site_v2.render_report_v2(doc, theme=theming.validate({}))
    home = doc["metadata"]["site_path"].lstrip("/") + "index.html"
    html = files[home].decode()
    hero = html.split('<header class="web-hero">')[1].split("</header>")[0]
    assert f'<span data-meta="title">{title}</span>' in hero          # the hero says which text it is
    visible, machine = v2build.web_page_check(_shown(doc), files)
    assert [(i.actual, i.message) for i in visible + machine] == []
    # no hole: a number the schema doesn't have still blocks, in the hero or anywhere on the page
    for bad, got in ((html.replace("</header>", "<p>About 99 stores</p></header>", 1), "99"),
                     (html.replace(f">{title}</span>", f">{title.replace('2026', '2027')}</span>", 1), None),
                     (html.replace(f'<span data-meta="title">{title}</span>', f"<span>{title}</span>", 1), "31st"),
                     (html.replace("</body>", "<p>As at 30th June, 2031</p></body>"), "30th")):
        visible, _ = v2build.web_page_check(_shown(doc), {home: bad.encode()})
        assert visible and all(i.severity == "blocking" for i in visible), bad[:80]
        assert got is None or got in [i.actual for i in visible]
    # the title's own numbers are accepted only as that title: the same digits in other words are not
    other = html.replace("</body>", "<p>31st 2026</p></body>")
    visible, _ = v2build.web_page_check(_shown(doc), {home: other.encode()})
    assert sorted(i.actual for i in visible) == ["2026", "31st"]


def test_a_first_heading_that_is_the_printed_title_is_the_pages_one_h1_shown_once():
    import re
    from app.v2 import build as v2build
    title = "Financial Results for the Quarter ended 30th June, 2026"
    body = "Gross Revenue up 12% at Rs. 22,374 crores"
    pages = [_content(1, title, body)]
    doc = _assemble(pages, {**META, "report_type": "quarterly_results"})
    assert doc["sections"][0]["heading_text"] == title
    doc = _named(doc, title)
    files = site_v2.render_report_v2(doc, theme=theming.validate({}))
    html = files[doc["metadata"]["site_path"].lstrip("/") + "index.html"].decode()
    h1s = re.findall(r"<h1\b[^>]*>(.*?)</h1>", html, re.S)
    assert len(h1s) == 1 and " ".join(re.sub(r"<[^>]+>", "", h1s[0]).split()) == title
    assert 'class="web-hero-title"' in html.split("</h1>")[0]          # in the hero
    assert _visible(html).count(title) == 1                            # shown once, not hidden
    assert "sr-only" not in h1s[0] and 'hidden' not in html.split("<h1")[1].split(">")[0]
    assert "data-fig=" in h1s[0] or not re.search(r"\d", title)        # its figures as figures
    assert 'class="v2-sec-h"' not in html                              # the section doesn't repeat it
    # the page the title is printed on starts at the title: its one anchor comes before the h1
    assert html.count('id="p1"') == 1 and html.index('id="p1"') < html.index("<h1")
    visible, machine = v2build.web_page_check(_shown(doc), files)
    assert visible + machine == []
    # a first heading that says another line keeps its own place, under the title
    doc2 = _named(_assemble(pages, {**META, "report_type": "quarterly_results"}), "Media Statement")
    html2 = site_v2.render_report_v2(doc2, theme=theming.validate({}))[doc2["metadata"]["site_path"].lstrip("/") + "index.html"].decode()
    assert _visible(html2).count(title) == 1 and 'class="v2-sec-h"' in html2
    assert len(re.findall(r"<h1\b", html2)) == 1


def test_a_cover_heading_that_is_the_printed_title_is_shown_once():
    import re
    first, second = "HINDALCO", "Earnings Presentation / Q2 FY26"
    page = _cover(first, second)
    page[1].update(page_title=first, title_ids=["p1-t1"])
    page[1]["blocks"] = [{"type": "heading", "level": 1, "ids": ["p1-t1"]}, {"type": "heading", "level": 2, "ids": ["p1-t2"]}]
    doc = _assemble([page, _content(2, "Highlights", "Revenue up 12%")],
                    {**META, "company": "Hindalco Industries Limited", "fiscal_year": 2026,
                     "fiscal_year_label": "FY26", "period": "q2", "period_label": "Q2 FY26"})
    doc = _named(doc, second)
    files = site_v2.render_report_v2(doc, theme=theming.validate({}))
    html = files[doc["metadata"]["site_path"].lstrip("/") + "index.html"].decode()
    h1s = re.findall(r"<h1\b[^>]*>(.*?)</h1>", html, re.S)
    assert len(h1s) == 1 and " ".join(re.sub(r"<[^>]+>", "", h1s[0]).split()) == second
    assert _visible(html).count(second) == 1
    # the cover's own heading, the logo name the hero doesn't show, is still on the page (not lost)
    assert re.search(r'<h2 id="[^"]*" class="v2-sec-h">(?:<[^>]+>)*HINDALCO(?:<[^>]+>)*</h2>', html)
    assert _visible(html).count("HINDALCO") == 1


def test_a_titles_words_printed_on_a_picture_stay_in_that_pictures_cut():
    from app.render import cutouts
    page = {"page": 25, "text": [{"id": "p25-t1", "text": "Carbon Positive for", "bbox": [128, 46, 346, 75]},
                                 {"id": "p25-t2", "text": "15 years", "bbox": [128, 74, 346, 140]},
                                 {"id": "p25-t3", "text": "in a row", "bbox": [128, 140, 204, 164]},
                                 {"id": "p25-t4", "text": "Over", "bbox": [10, 198, 48, 218]}],
            "images": [{"id": "p25-i1", "bbox": [0, 0, 960, 540]},           # the page's ground
                       {"id": "p25-i2", "bbox": [87, 31, 420, 186]}],         # the badge the title is printed on
            "drawings": []}
    s1 = {"id": "s1", "heading_ids": ["p25-t1", "p25-t2", "p25-t3"], "heading_joined_ids": ["p25-t2", "p25-t3"]}
    doc = {"pages": [{"page": 25, "width": 960, "height": 540}], "sections": [s1, {"id": "s2", "heading_ids": ["p25-t4"]}]}
    pp = cutouts.page_pieces([{"page": 25, "pieces": page}])
    # a title that took the badge's other lines so it isn't cut mid-phrase: the badge keeps its lettering, whole
    assert site_v2._heads_taken(doc, pp) == {"p25-t4"}
    # a title set in one type over a picture (the page's own title on a banner) is the page's title, as ever
    s1.pop("heading_joined_ids")
    assert site_v2._heads_taken(doc, pp) == {"p25-t1", "p25-t2", "p25-t3", "p25-t4"}
    s1["heading_joined_ids"] = ["p25-t2", "p25-t3"]
    page["images"][1]["plain"] = True                                         # a flat colour is a panel, not a picture
    assert site_v2._heads_taken(doc, cutouts.page_pieces([{"page": 25, "pieces": page}])) == \
        {"p25-t1", "p25-t2", "p25-t3", "p25-t4"}


def test_a_title_says_which_lines_joined_it_so_it_isnt_cut_mid_phrase():
    doc = _assemble([_cover("Announcing Strategic Acquisition of", "Mother Sparsh Baby Care Pvt. Ltd.")])
    assert doc["sections"][0]["heading_joined_ids"] == ["p1-t2"]
    doc = _assemble([_cover("Creating Enduring Value", "Focus on FMCG Business")])
    assert "heading_joined_ids" not in doc["sections"][0]
