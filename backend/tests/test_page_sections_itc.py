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


def test_separators_repeated_round_the_page_number_are_not_content():
    """"| 9 |" round a slide's page number: the number is a page number, the bars are page
    furniture repeated identically at the same place on every page: left out. Marks that
    don't repeat so are left where they are."""
    def make(doc):
        for n in range(1, 5):
            p = titled(doc, f"Slide title number {'one two three four'.split()[n - 1]}", footer=f"| {n} |")
            if n == 2:
                p.insert_text((400, 300), "| |", fontname="hebo", fontsize=14)
    s = extract(build(make))
    for p in s["pages"]:
        left_out = {e["text"]: e.get("reason") for e in p["excluded_header_footer"]}
        assert left_out.get("|") == "decoration"
    texts = ["".join(r.get("t", "") for r in b["runs"]) for x in s["sections"] for b in x["blocks"] if b["type"] == "paragraph"]
    assert "| |" in texts            # mid-page on one slide only: not furniture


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
    """The deck's Contents: "Key Highlights" in the title bar of three slides is one chapter,
    listed once, and "(high-teens growth)" lower on one of them is no chapter; "FMCG Others"
    opening a divider halfway down a page and then two slides' title bars is one chapter, listed
    once, and "Quarterly Trends" under it on a slide is no chapter. A title repeated in the same
    place on half the report's pages is its running title: no chapter, and a page opening with
    it continues the chapter before."""
    from app.render import site
    secs = [_sec(1, 1, "Results overview"), _sec(2, 2, "Key Highlights: Q2 FY27"),
            _sec(3, 3, "Key Highlights"), _sec(4, 3, "(high-teens growth)", top=200, h=18),
            _sec(5, 4, "Key Highlights"), _sec(6, 5, "Key Highlights"),
            _sec(7, 6, "FMCG Others", top=270, h=28), _sec(8, 7, "FMCG Others"), _sec(9, 8, "FMCG Others"),
            _sec(10, 8, "Quarterly Trends", top=250, h=18), _sec(11, 9, "Agri Business"),
            *[_sec(12 + k, 10 + k, f"Financial statement part {'abcd'[k]}") for k in range(4)]]
    chapters = site.report_chapters(secs, None, {}, page_count=13)
    titles = [c["title"] for c in chapters]
    assert titles.count("FMCG Others") == 1 and titles.count("Key Highlights") == 1
    assert "(high-teens growth)" not in titles and "Quarterly Trends" not in titles
    highlights = next(c for c in chapters if c["title"] == "Key Highlights")
    assert {"s3", "s4", "s5", "s6"} <= set(highlights["section_ids"])
    others = next(c for c in chapters if c["title"] == "FMCG Others")
    assert others["start_id"] == "s7" and {"s8", "s9", "s10"} <= set(others["section_ids"])
    # the same line in the same place on 7 of 13 pages: the report's running title
    running = [_sec(1, 1, "Results overview")] + [_sec(1 + n, n, "Acme Quarterly Update") for n in range(2, 9)] + \
        [_sec(20 + k, 9 + k, f"Financial statement part {'abcde'[k]}") for k in range(5)]
    titles = [c["title"] for c in site.report_chapters(running, None, {}, page_count=13)]
    assert "Acme Quarterly Update" not in titles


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
    secs[2]["blocks"] = [{"id": "b1", "type": "chart", "extracted": False, "source": {"page": 3, "bbox": [0, 0, 1, 1]}}]
    chapters = site.report_chapters(secs, None, {}, page_count=13)
    footprint = next(c for c in chapters if c["title"].startswith("Expanding Footprint"))
    assert footprint["section_ids"][:2] == ["s3", "s4"]
    infotech = next(c for c in chapters if c["title"].startswith("ITC Infotech"))
    assert "s3" not in infotech["section_ids"]
    # text at the top of the page carries on the chapter before (an answer over the page break)
    secs[2]["blocks"] = [{"id": "b1", "type": "paragraph", "runs": [{"t": "and so on."}], "source": {"page": 3, "bbox": [0, 0, 1, 1]}}]
    chapters = site.report_chapters(secs, None, {}, page_count=13)
    assert "s3" in next(c for c in chapters if c["title"].startswith("ITC Infotech"))["section_ids"]



# ------------------------------------------------------------------ round 3
def test_source_lines_and_footnotes_are_small_notes_with_their_own_lines():
    """The deck's p4 and p29: "*Financial Year: Apr-Mar  Source: IMF WEO" and "Exceptional
    items: / CY: … / LY: …" set small at the foot of the slide are notes (never body text, never
    list items), their lines kept apart; a bullet in nearly body-size type at the foot is not."""
    def make(doc):
        p = doc.new_page(width=960, height=540)
        p.insert_text((40, 50), "Key Financials", fontname="hebo", fontsize=24)
        for k, line in enumerate(BODY * 3):
            p.insert_text((40, 100 + 18 * k), line, fontname="helv", fontsize=16)
        p.insert_text((40, 478), "- West Asia led disruptions pose downside risks", fontname="helv", fontsize=15)
        p.insert_text((40, 500), "Exceptional items:", fontname="helv", fontsize=12)
        p.insert_text((40, 514), "CY: Expenses incurred in relation to the acquisition", fontname="helv", fontsize=12)
        p.insert_text((40, 528), "LY: Proceeds received on final settlement of the claim", fontname="helv", fontsize=12)
        p.insert_text((600, 528), "*Financial Year: Apr-Mar  Source: IMF WEO", fontname="helv", fontsize=12)
        titled(doc, "Outlook")
    s = extract(build(make))
    blocks = [b for x in s["sections"] for b in x["blocks"] if b["source"]["page"] == 1]
    text = lambda b: "".join(r.get("t", "#") for r in b["runs"])  # noqa: E731
    notes = [text(b) for b in blocks if b.get("footnote")]
    assert any(t.startswith("Exceptional items:\nCY:") and "\nLY:" in t for t in notes)
    assert any(t.startswith("*Financial Year") for t in notes)
    assert not any("West Asia" in t for t in notes)
    assert all(b.get("list") is None for b in blocks if b.get("footnote"))
    order = story.document_order(s, story.document_layout(s, {}))
    shown = [b for sec in s["sections"] for b in order[sec["id"]] if b.get("footnote")]
    assert len(shown) == len(notes)          # never mended into a list item or another paragraph


def test_ocr_read_off_a_photo_never_becomes_text():
    """The deck's p22, a scanned slide with a phone screenshot on it: OCR read the screen's
    tiny, uncertain words ("arSateh ure to A ara"); they are not the page's text. Small but
    clearly read print (a scanned board list) is kept."""
    from app.extraction import layout
    from app.extraction.pdf import Word

    def el(text, size, conf):
        return layout.TextEl("paragraph", [[Word(t, (0, 0, 10, size), conf, size) for t in text.split()]], size)
    assert schema_builder._read_off_a_photo(el("fora first, arSateh ure to A ara", 8.9, 0.3), 10.0)
    assert schema_builder._read_off_a_photo(el("SEE VIDEOS FROM OTHER FARMERS", 4.1, 0.96), 10.0)
    assert not schema_builder._read_off_a_photo(el("Navin Agarwal Hemant Bhargava", 7.0, 0.94), 7.0)
    assert not schema_builder._read_off_a_photo(el("Agri Business", 21.1, 0.96), 10.0)
    assert not schema_builder._read_off_a_photo(el("anything at all", 3.0, 0.2), 0.0)   # no text layer to compare with


def test_a_divider_slide_opens_the_next_chapter_instead_of_a_page_of_its_own():
    """The deck's p3 ("Macro Economic Context", alone on its slide): not a near-empty web page of
    its own; its chapter takes in the chapter after it. A chapter with text is never folded."""
    from app.render import site
    def sec(i, page, heading, blocks=()):
        return {"id": f"s{i}", "heading_text": heading, "source": {"page": page}, "blocks": list(blocks)}
    para = {"type": "paragraph", "runs": [{"t": "text"}]}
    by_id = {x["id"]: x for x in [sec(1, 1, "Home", [para]), sec(2, 3, "Macro Economic Context"),
                                   sec(3, 4, "Global Growth moderating", [para]), sec(4, 6, "Weakest Monsoon", [para]),
                                   sec(5, 7, "Agri Business", [{"type": "chart", "extracted": False}]),
                                   sec(6, 9, "Financials", [para])]}
    chapters = [{"slug": sid, "title": by_id[sid]["heading_text"], "start_id": sid, "section_ids": [sid]} for sid in by_id]
    out = site.fold_dividers(chapters, by_id)
    assert [c["start_id"] for c in out] == ["s1", "s2", "s4", "s5", "s6"]
    assert out[1]["section_ids"] == ["s2", "s3"] and out[1]["title"] == "Macro Economic Context"
    # p7's divider isn't followed by a chapter on the next page: it stays as it is
    assert out[3]["section_ids"] == ["s5"]


def test_the_cover_chapter_is_never_folded_as_a_divider():
    """A cover (title and picture on page 1) looks like a divider slide; its chapter is the
    report's front page, so it doesn't take in the next chapter. Which chapter is the cover is the
    page found to be the cover, not the chapter's position."""
    from app.render import site
    pic = {"type": "chart", "extracted": False}
    by_id = {"s1": {"id": "s1", "source": {"page": 1}, "blocks": [pic]},
             "s2": {"id": "s2", "source": {"page": 2}, "blocks": [pic]},
             "s3": {"id": "s3", "source": {"page": 3}, "blocks": [{"type": "paragraph", "runs": [{"t": "x"}]}]}}
    chapters = [{"slug": s, "title": s, "start_id": s, "section_ids": [s]} for s in by_id]
    assert [c["section_ids"] for c in site.fold_dividers(chapters, by_id, cover_page=1)] == [["s1"], ["s2", "s3"]]
    # no cover found: page 1 is a divider like any other
    assert [c["section_ids"] for c in site.fold_dividers(chapters, by_id)] == [["s1", "s2"], ["s3"]]


# ------------------------------------------------------------------ round 4
def test_a_figure_with_its_unit_is_not_a_title():
    """The sustainability report's p7: "₹9.34 billion" set large is a figure, not the page's title."""
    from app.extraction.page_titles import is_wordy
    assert not is_wordy("₹9.34 billion") and not is_wordy("~9 million") and is_wordy("Triple Bottomline Performance")


def test_a_title_set_over_two_lines_is_one_heading():
    """The annual report's p3: "ITC: Building a Future-Forward Enterprise" / "for a Viksit Bharat"."""
    from app.extraction import layout
    from app.extraction.page_titles import title_continuation
    from app.extraction.pdf import Word

    def el(kind, text, y):
        ws, x = [], 70.0
        for t in text.split():
            ws.append(Word(t, (x, y, x + 11 * len(t), y + 37), 1.0, 22.0, True))
            x += 11 * len(t) + 6
        return layout.TextEl(kind, [ws], 22.0)
    title = el("heading", "ITC: Building a Future-Forward Enterprise", 97)
    more = el("paragraph", "for a Viksit Bharat", 123)
    body = el("paragraph", "Mission and values", 300)
    assert title_continuation([title, more, body], title) == [more]


def test_a_numbered_bold_line_is_a_heading_and_ocr_read_off_a_logo_is_not():
    """Financial statements: "5. Loans" in bold on its own line opens a section; "MENA" read
    off the logo with low confidence never does."""
    from app.extraction import layout
    from app.extraction.pdf import Word
    words = lambda text, bold=True, conf=1.0: [Word(t, (0, 0, 10, 10), conf, 9.0, bold) for t in text.split()]  # noqa: E731
    assert schema_builder._numbered_title(layout.TextEl("paragraph", [words("5. Loans")], 9.0))
    assert schema_builder._numbered_title(layout.TextEl("paragraph", [words("1. Material Accounting Policies (Contd.)")], 9.0))
    assert not schema_builder._numbered_title(layout.TextEl("paragraph", [words("5. Loans", bold=False)], 9.0))
    assert not schema_builder._numbered_title(layout.TextEl("paragraph", [words(
        "1. The above Statement of Cash Flows has been prepared under the method")], 9.0))
    assert schema_builder._ocr_garbage_text(layout.TextEl("heading", [words("MENA", conf=0.44)], 12.0))


def _sec4(i, page, heading, kinds=("paragraph",), extra_pages=()):
    blocks = [{"id": f"b{i}{k}", "type": t, "runs": [{"t": "text"}], "source": {"page": page}} for k, t in enumerate(kinds)]
    blocks += [{"id": f"b{i}x{n}", "type": "paragraph", "runs": [{"t": "more"}], "source": {"page": n}} for n in extra_pages]
    return {"id": f"s{i}", "type": "other", "heading": [{"t": heading}] if heading else [], "heading_text": heading,
            "slug": heading.lower().replace(" ", "-") or f"other-{i}", "source": {"page": page, "bbox": [0, 90, 300, 116]},
            "blocks": blocks}


def test_a_chapter_too_long_for_one_web_page_is_split_at_its_own_headings():
    """The financial statements' notes: one running title over twenty pages. The web page is
    split at the notes' own headings, each part a few PDF pages, never under a title listed twice."""
    from app.render import site
    secs = [_sec4(1, 7, "Notes to the Financial Statements", extra_pages=(8,)),
            _sec4(2, 9, "1. Accounting Policies (Contd.)", extra_pages=(10, 11)),
            _sec4(3, 12, "2. Use of estimates", extra_pages=(13, 14, 15)),
            _sec4(4, 16, "1. Accounting Policies (Contd.)"), _sec4(5, 17, "4. Investments", extra_pages=(18, 19))]
    by_id = {x["id"]: x for x in secs}
    chapter = {"slug": "notes", "title": "Notes to the Financial Statements", "type": "other",
               "section_ids": [x["id"] for x in secs], "start_id": "s1", "from_headings": True}
    out = site.split_long_chapters([chapter], by_id)
    assert [c["title"] for c in out] == ["Notes to the Financial Statements", "2. Use of estimates",
                                         "1. Accounting Policies (Contd.)"]
    assert sum(len(c["section_ids"]) for c in out) == len(secs)


def test_a_pages_anchor_is_on_every_web_page_that_shows_its_content():
    """The FAQ's p15: the answer to Q19 runs over the page break (its anchor is there), and
    Q20 starts lower on the page on the next web page: that page carries #p15 too."""
    from app.render import site
    secs = {"s1": _sec4(1, 14, "Q19. Acquisitions", extra_pages=(15,)), "s2": _sec4(2, 15, "Q20. Dividends")}
    anchors = {"s1": [14, 15]}
    c2 = {"section_ids": ["s2"]}
    assert site.chapter_anchors(c2, secs, anchors, {}, set(), set()) == {"s2": [15]}
    c1 = {"section_ids": ["s1"]}
    assert site.chapter_anchors(c1, secs, anchors, {}, set(), set()) == {"s1": [14, 15]}


def test_the_contents_page_keeps_all_but_its_list_of_links():
    """The contents page: its entries ("Chairman's Message 2", "Social Stewardship 136-237",
    "i-xxiv") are the sidebar's links; a note or a photo on it stays."""
    from app.render import site
    para = lambda t: {"type": "paragraph", "runs": [{"t": t}]}  # noqa: E731
    assert site._contents_entry(para("Chairman's Message 2"))
    assert site._contents_entry(para("Social Stewardship 136-237"))
    assert site._contents_entry(para("ITC: Building a Future-Forward Enterprise i-xxiv"))
    assert site._contents_entry({"type": "table", "rows": []})
    assert not site._contents_entry(para("To know more about ITC, scan this"))
    assert not site._contents_entry({"type": "chart", "extracted": False})


def test_the_chapters_title_is_its_visible_h1_not_repeated_below():
    """A divider's rebuilt page that carries the title in a small panel heading: the title is
    taken out of it (the chapter's h1 shows it); a page without that heading is left alone."""
    from app.render import site
    page = ('<section class="ai-page"><div class="ai-panel"><h2 class="ai-h ai-h-a" style="font-size:1.00em">'
            'Fresh Food Business</h2></div><figure class="ai-figure"><img src="x.webp" alt=""></figure></section>')
    out = str(site._without_title(page, "Fresh Food Business", ""))
    assert "Fresh Food Business" not in out and "<img" in out and "ai-panel" not in out
    assert site._without_title(page, "Agri Business", "") is None


def test_a_marked_footnote_set_inside_a_slide_picture_is_kept_as_a_note():
    """The deck's p15/p23/p27: "*Owned by ITC", "^Annual RunRate basis" at the foot of a slide
    the page reader took as one picture: taken out of the picture's words as notes."""
    from app.extraction import layout
    from app.extraction.pdf import Word
    w = lambda t, x, y, size: Word(t, (x, y, x + 6 * len(t), y + size), 1.0, size)  # noqa: E731
    # the page refers to the note with the same mark after a word ("Classic*")
    axis = [w("Classic*", 40, 100, 16), w("*Owned", 10, 520, 12), w("by", 60, 520, 12), w("ITC", 80, 520, 12),
            w("Q2", 300, 470, 12), w("FY27", 320, 470, 12)]
    chart = layout.ChartEl((0, 0, 960, 540), extracted=False, labels=[], axis=list(axis))
    notes = schema_builder._marked_notes_off_charts([chart], 16.0, 540)
    assert [" ".join(x.text for x in n.words) for n in notes] == ["*Owned by ITC"]
    assert [x.text for x in chart.axis] == ["Classic*", "Q2", "FY27"]


def test_a_foot_line_whose_mark_the_page_never_refers_to_is_not_a_footnote():
    """A footnote's mark is one the page also sets right after a word ("VAAP*", "ARR^"), decided by
    the page itself, not a list of marks: a small foot line led by a bullet the page never uses
    as a reference stays the chart's text, and a mark of any kind the page does refer to
    ("‡", "#", a symbol) is a footnote's."""
    from app.extraction import layout
    from app.extraction.pdf import Word
    w = lambda t, x, y, size: Word(t, (x, y, x + 6 * len(t), y + size), 1.0, size)  # noqa: E731
    axis = [w("Brands", 40, 100, 16), w("•", 10, 520, 12), w("Market", 30, 520, 12), w("share", 80, 520, 12)]
    chart = layout.ChartEl((0, 0, 960, 540), extracted=False, labels=[], axis=list(axis))
    assert schema_builder._marked_notes_off_charts([chart], 16.0, 540) == []
    axis = [w("Revenue‡", 40, 100, 16), w("‡Excluding", 10, 520, 12), w("excise", 90, 520, 12)]
    chart = layout.ChartEl((0, 0, 960, 540), extracted=False, labels=[], axis=list(axis))
    notes = schema_builder._marked_notes_off_charts([chart], 16.0, 540)
    assert [" ".join(x.text for x in n.words) for n in notes] == ["‡Excluding excise"]


def test_a_photo_page_titled_in_its_title_bar_is_not_a_divider_and_a_quarter_is_not_a_question():
    from app.render import site, story
    def sec(i, page, heading, top, blocks=()):
        return {"id": f"s{i}", "heading_text": heading, "source": {"page": page, "bbox": [20, top, 300, top + 24]},
                "blocks": list(blocks)}
    para = {"type": "paragraph", "runs": [{"t": "text"}]}
    by_id = {x["id"]: x for x in [sec(1, 1, "Home", 20, [para]), sec(2, 20, "Impactful Brand Integration", 21),
                                   sec(3, 21, "Clutter-breaking Communication", 21, [para])]}
    chapters = [{"slug": sid, "title": by_id[sid]["heading_text"], "start_id": sid, "section_ids": [sid]} for sid in by_id]
    heights = {1: 540, 20: 540, 21: 540}
    assert len(site.fold_dividers(chapters, by_id, heights=heights)) == 3
    # the same page with its name set low (below the title part of the page) is a divider
    by_id["s2"]["source"]["bbox"] = [20, 300, 300, 324]
    assert [c["section_ids"] for c in site.fold_dividers(chapters, by_id, heights=heights)] == [["s1"], ["s2", "s3"]]
    schema = {"figures": {}}
    assert story.question_parts(schema, {"heading": [{"t": "Q2 FY27 Results"}]}) is None
    assert story.question_parts(schema, {"heading": [{"t": "Q1. What is ITC's Vision?"}]}) is not None


def test_a_heading_repeated_on_a_chapters_page_is_shown_once():
    from app.render import site
    by_id = {"s1": {"heading_text": "Key Highlights"}, "s2": {"heading_text": "Key Highlights"},
             "s3": {"heading_text": "Key Highlights"}, "s4": {"heading_text": "Outlook"}}
    c = {"title": "Key Highlights", "start_id": "s1", "section_ids": ["s1", "s2", "s3", "s4"]}
    assert site.repeated_heads(c, by_id) == {"s2", "s3"}
