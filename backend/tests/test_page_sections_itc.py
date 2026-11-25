"""Page and section integrity on slide decks (the ITC Q2 FY27 deck's pages, rebuilt in the test).

- every page opens a section of its own: a divider slide whose name isn't at the top (it sits
  halfway down a side panel) is titled by its most prominent line, never folded into the page
  before it; a page with no title at all is an untitled section of its own;
- the smaller phrase beside a slide's title in its title bar (its tagline) is the section's
  subheading, never its name, even when it starts a little higher than the title;
- text made only of separators ("| |" round a slide's page number) is never content.

The PDFs are built here: slides (960 x 540), 12pt body, 24pt titles.
"""
from __future__ import annotations

import pymupdf

from app.extraction import schema_builder
from app.render import story

META = {"company_name": "Acme Industries", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore"}
BODY = ["Our business grew across every region this quarter, led by strong demand.",
        "Margins improved as input costs eased and efficiency programmes delivered.",
        "We continued to invest in brands, distribution and new product development."]


def picture(page, rect, shade=170):
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40), 0)
    pix.clear_with(shade)
    page.insert_image(pymupdf.Rect(*rect), pixmap=pix, keep_proportion=False)


def titled(doc, title, body=BODY, footer=None):
    p = doc.new_page(width=960, height=540)
    p.insert_text((40, 50), title, fontname="hebo", fontsize=24)
    y = 100
    for line in body:
        p.insert_text((40, y), line, fontname="helv", fontsize=12)
        y += 18
    if footer:
        p.insert_text((900, 532), footer, fontname="hebo", fontsize=12)
    return p


def divider(doc, name_lines, footer=None):
    """A divider slide drawn as pictures: a side panel and a photo, its name over the panel
    halfway down the page."""
    p = doc.new_page(width=960, height=540)
    picture(p, (0, 0, 420, 540), shade=30)
    picture(p, (420, 0, 960, 540), shade=200)
    y = 280
    for line in name_lines:
        p.insert_text((40, y), line, fontname="hebo", fontsize=28, color=(1, 1, 1))
        y += 34
    if footer:
        p.insert_text((900, 532), footer, fontname="hebo", fontsize=12)
    return p


def build(make) -> bytes:
    doc = pymupdf.open()
    make(doc)
    data = doc.tobytes()
    doc.close()
    return data


def extract(pdf: bytes) -> dict:
    schema, _ = schema_builder.extract(pdf, META, llm=None)
    return schema


def pages_of(sec: dict) -> set[int]:
    return {b["source"]["page"] for b in sec["blocks"]} | {(sec.get("source") or {}).get("page")}


def test_a_divider_slide_gets_its_own_section_titled_by_its_name():
    """The deck's p26: the name ("Fresh Food Business") is white type over a navy side panel,
    halfway down the page. Its pictures were appended to the previous page's section."""
    def make(doc):
        titled(doc, "Paperboards, Paper & Packaging")
        divider(doc, ["Fresh Food Business"])
        titled(doc, "Fresh Food Business", body=BODY[:2])
    s = extract(build(make))
    first = next(x for x in s["sections"] if x["heading_text"] == "Paperboards, Paper & Packaging")
    assert pages_of(first) == {1}
    own = [x for x in s["sections"] if (x.get("source") or {}).get("page") == 2]
    assert own and own[0]["heading_text"] == "Fresh Food Business"
    assert next(p for p in s["pages"] if p["page"] == 2)["title"] == "Fresh Food Business"


def test_a_divider_name_wrapped_over_two_lines_is_one_title():
    def make(doc):
        titled(doc, "Agri Business")
        divider(doc, ["Paperboards, Paper &", "Packaging"])
    s = extract(build(make))
    own = [x for x in s["sections"] if (x.get("source") or {}).get("page") == 2]
    assert own and own[0]["heading_text"] == "Paperboards, Paper & Packaging"


def test_a_page_without_a_title_is_a_section_of_its_own_and_a_sentence_still_carries_over():
    """A page with no title isn't folded into the page before it: it is an untitled section of
    its own page. A sentence the PDF carries over the page break still reads as one paragraph."""
    def make(doc):
        titled(doc, "Management commentary", body=BODY + ["Growth was broad based across"])
        p = doc.new_page(width=960, height=540)
        p.insert_text((40, 60), "all of our businesses and every region.", fontname="helv", fontsize=12)
        for k, line in enumerate(BODY):
            p.insert_text((40, 100 + 18 * k), line, fontname="helv", fontsize=12)
    s = extract(build(make))
    commentary = next(x for x in s["sections"] if x["heading_text"] == "Management commentary")
    assert pages_of(commentary) == {1}
    page2 = [x for x in s["sections"] if (x.get("source") or {}).get("page") == 2]
    assert len(page2) == 1 and page2[0]["heading_text"] == "" and pages_of(page2[0]) == {2}
    order = story.document_order(s, story.document_layout(s, {}))
    text = lambda b: "".join(r.get("t", "") for r in b["runs"])  # noqa: E731
    assert text(order[commentary["id"]][-1]).endswith("Growth was broad based across all of our businesses and every region.")
    assert not any(text(b).startswith("all of our") for b in order[page2[0]["id"]])


def test_the_tagline_beside_the_title_is_the_subheading_not_the_name():
    """The deck's p9: "Key Highlights: Q2 FY27" on the left of the title bar; "Robust growth
    across" / "Non-Cigarette Segments" on the right in smaller type, its first line set a little
    higher than the title. The title names the section; the tagline is its subheading."""
    def make(doc):
        p = doc.new_page(width=960, height=540)
        p.insert_text((25, 42), "Key Highlights: Q2 FY27", fontname="hebo", fontsize=24)
        p.insert_text((680, 30), "Robust growth across", fontname="hebo", fontsize=20)
        p.insert_text((668, 54), "Non-Cigarette Segments", fontname="hebo", fontsize=20)
        for k, line in enumerate(BODY):
            p.insert_text((40, 140 + 18 * k), line, fontname="helv", fontsize=12)
        titled(doc, "Outlook")
    s = extract(build(make))
    page1 = [x for x in s["sections"] if (x.get("source") or {}).get("page") == 1]
    assert page1[0]["heading_text"] == "Key Highlights: Q2 FY27"
    # each line of the title bar's phrase as the PDF sets it, never run into the title
    assert page1[0]["subheading_text"] == "Robust growth across\nNon-Cigarette Segments"
    assert {"t": "\n"} in page1[0]["subheading"]
    assert all(x["heading_text"] not in ("Robust growth across", "Non-Cigarette Segments") for x in s["sections"])
    assert len(page1[0]["blocks"]) >= 1


def test_text_made_only_of_separators_is_not_content():
    """"| 9 |" round a slide's page number: the number is a page number, the bars are page
    furniture that repeats at the same place on every page; a "| |" anywhere else on its own is
    nothing to read either. Neither becomes a paragraph."""
    def make(doc):
        for n in range(1, 5):
            p = titled(doc, f"Slide title number {'one two three four'.split()[n - 1]}", footer=f"| {n} |")
            if n == 2:
                p.insert_text((400, 300), "| |", fontname="hebo", fontsize=14)
    s = extract(build(make))
    paras = [b for x in s["sections"] for b in x["blocks"] if b["type"] == "paragraph"]
    assert paras
    assert not any(not any(c.isalnum() for r in b["runs"] for c in r.get("t", "")) and not any("f" in r for r in b["runs"])
                   for b in paras)
    for p in s["pages"]:
        left_out = {e["text"]: e.get("reason") for e in p["excluded_header_footer"]}
        assert left_out.get("|") == "decoration"


def test_a_banner_lower_down_does_not_beat_the_title_bar():
    """The deck's p14, a slide drawn as a picture: "FMCG Cigarettes - Q2 FY27" in the title bar
    where the deck's slides carry their titles, a larger "Navigating Tax Increase" banner under
    it. The title bar's line names the page."""
    def make(doc):
        for t in ("Global growth moderating", "Weakest monsoon in ten years", "Macro environment"):
            titled(doc, t)
        p = doc.new_page(width=960, height=540)
        picture(p, (0, 0, 960, 470), shade=230)
        p.insert_text((40, 50), "FMCG Cigarettes - Q2 FY27", fontname="hebo", fontsize=24)
        p.insert_text((340, 150), "Navigating Tax Increase", fontname="hebo", fontsize=28)
    s = extract(build(make))
    assert next(p for p in s["pages"] if p["page"] == 4)["title"] == "FMCG Cigarettes - Q2 FY27"


def _sec(i, page, heading, top=20.0, h=24.0):
    return {"id": f"s{i}", "type": "other", "heading": [{"t": heading}] if heading else [], "heading_text": heading,
            "slug": heading.lower().replace(" ", "-") or f"other-{i}",
            "source": {"page": page, "bbox": [20.0, top, 300.0, top + h]}, "blocks": []}


def test_contents_lists_each_chapter_once_and_a_continued_page_never_starts_one():
    """The deck's Contents: "Key Highlights" in the title bar of three slides (a running title)
    continues the chapter before it, and "(high-teens growth)" lower on one of them is no
    chapter; "FMCG Others" opening a divider halfway down a page and then two slides' title
    bars is one chapter, listed once, and "Quarterly Trends" under it on a slide is no chapter."""
    from app.render import site
    secs = [_sec(1, 1, "Results overview"), _sec(2, 2, "Key Highlights: Q2 FY27"),
            _sec(3, 3, "Key Highlights"), _sec(4, 3, "(high-teens growth)", top=200, h=18),
            _sec(5, 4, "Key Highlights"), _sec(6, 5, "Key Highlights"),
            _sec(7, 6, "FMCG Others", top=270, h=28), _sec(8, 7, "FMCG Others"), _sec(9, 8, "FMCG Others"),
            _sec(10, 8, "Quarterly Trends", top=250, h=18), _sec(11, 9, "Agri Business"),
            *[_sec(12 + k, 10 + k, f"Financial statement part {'abcd'[k]}") for k in range(4)]]
    chapters = site.report_chapters(secs, None, {}, page_count=13)
    titles = [c["title"] for c in chapters]
    assert titles.count("FMCG Others") == 1
    assert "Key Highlights" not in titles and "(high-teens growth)" not in titles and "Quarterly Trends" not in titles
    highlights = next(c for c in chapters if c["title"] == "Key Highlights: Q2 FY27")
    assert {"s3", "s4", "s5", "s6"} <= set(highlights["section_ids"])
    others = next(c for c in chapters if c["title"] == "FMCG Others")
    assert others["start_id"] == "s7" and {"s8", "s9", "s10"} <= set(others["section_ids"])


def test_a_smaller_heading_over_the_title_is_its_subheading_not_a_second_section():
    """An annual report's pages carry the report's chapter line in smaller type over each
    page's own title: the title names the page's section, the line over it is the subheading,
    and the page's text stays under the title."""
    def make(doc):
        for t in ("FMCG: Core & Adjacencies", "Portfolios developed for the future", "Agri business overview"):
            p = doc.new_page(width=595, height=842)
            p.insert_text((130, 78), "Future-Forward Enterprise for a Viksit Bharat", fontname="hebo", fontsize=14)
            p.insert_text((45, 118), t, fontname="hebo", fontsize=22)
            for k, line in enumerate(BODY):
                p.insert_text((45, 170 + 16 * k), line[:70], fontname="helv", fontsize=10)
    s = extract(build(make))
    for n, t in enumerate(("FMCG: Core & Adjacencies", "Portfolios developed for the future", "Agri business overview"), start=1):
        on_page = [x for x in s["sections"] if (x.get("source") or {}).get("page") == n]
        assert on_page[0]["heading_text"] == t
        assert on_page[0]["subheading_text"] == "Future-Forward Enterprise for a Viksit Bharat"
        assert len(on_page[0]["blocks"]) >= 1



# ------------------------------------------------------------------ round 2
def test_a_title_a_few_pages_share_stays_their_title_and_the_chapter_line_over_them_does_not():
    """ITC's annual report: the report's chapter line ("Future-Forward Enterprise ...") in small
    type over every page's own title is a running title; "Portfolios Developed for the Future",
    the largest line of four pages in a row, is each of those pages' title, not a running one."""
    names = ["FMCG: Core & Adjacencies", "Health and nutrition overview"] + \
        ["Portfolios Developed for the Future"] * 4 + ["Agri business overview", "Paperboards and packaging",
                                                      "Hotels business", "Information technology", "Our people",
                                                      "Board of directors"]
    def make(doc):
        for t in names:
            p = doc.new_page(width=595, height=842)
            p.insert_text((130, 78), "Future-Forward Enterprise for a Viksit Bharat", fontname="hebo", fontsize=14)
            p.insert_text((45, 118), t, fontname="hebo", fontsize=22)
            for k, line in enumerate(BODY):
                p.insert_text((45, 170 + 16 * k), line[:70], fontname="helv", fontsize=10)
    s = extract(build(make))
    assert [p["title"] for p in s["pages"]] == names


def test_ocr_read_off_a_logo_is_never_a_title():
    """The deck's p22, a scanned slide: OCR read "imX" off the logo in large type; the page's
    largest legible line is its name."""
    from app.extraction import layout
    from app.extraction.pdf import PageData, Word

    def el(kind, text, y, size, conf):
        ws, x = [], 40.0
        for t in text.split():
            ws.append(Word(t, (x, y, x + size * 0.6 * len(t), y + size), conf, size))
            x += size * 0.6 * len(t) + size * 0.3
        return layout.TextEl(kind, [ws], size)
    junk, name = el("heading", "imX", 134, 28.6, 0.0), el("paragraph", "Agri Business", 273, 21.1, 0.96)
    page = PageData(1, 960, 540, "ocr", junk.words + name.words, "scanned")
    assert schema_builder._legible(page, [junk, name]) == [name]
    from app.extraction import page_titles
    assert page_titles.page_titles({1: ([junk, name], 16.0, 540)})[1] is junk      # the junk wins unless set aside
    assert page_titles.page_titles({1: (schema_builder._legible(page, [junk, name]), 16.0, 540)})[1] is name


def test_a_figures_label_on_a_picture_is_not_a_title():
    """A KPI tile drawn as a picture: "95+" in large type over "Destinations" is a figure and
    its label, never the page's title."""
    from app.extraction.page_titles import _labels_a_figure
    from app.extraction.pdf import Word
    figure = [Word("95+", (437, 166, 470, 213), 1.0, 26.2)]
    label = [Word("Destinations", (437, 193, 506, 211), 1.0, 10.5)]
    far = [Word("Destinations", (437, 300, 506, 318), 1.0, 10.5)]
    assert _labels_a_figure(label, [figure, label])
    assert not _labels_a_figure(far, [figure, far])


def test_a_chapter_opening_halfway_down_a_page_takes_the_untitled_top_of_its_page():
    """ITC's annual report p26: no title at its top, a heading ("Expanding Footprint ...")
    halfway down that starts a chapter. The page's untitled top goes with that chapter, so the
    page's content and its #p26 anchor are on one web page."""
    from app.render import site
    secs = [_sec(1, 1, "Results overview"), _sec(2, 2, "ITC Infotech: Driving NextGen"),
            _sec(3, 3, ""), _sec(4, 3, "Expanding Footprint: Select New Openings", top=339, h=16),
            *[_sec(5 + k, 4 + k, f"Financial statement part {'abcdefghij'[k]}") for k in range(10)]]
    secs[2]["blocks"] = [{"id": "b1", "type": "paragraph", "runs": [{"t": "Hotels"}], "source": {"page": 3, "bbox": [0, 0, 1, 1]}}]
    chapters = site.report_chapters(secs, None, {}, page_count=13)
    footprint = next(c for c in chapters if c["title"].startswith("Expanding Footprint"))
    assert footprint["section_ids"][:2] == ["s3", "s4"]
    infotech = next(c for c in chapters if c["title"].startswith("ITC Infotech"))
    assert "s3" not in infotech["section_ids"]
