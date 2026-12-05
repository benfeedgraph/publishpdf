"""Headings round two: a bold line centred alone on a page of running text is a heading, and a
left-aligned one under it is one level below; a last word with its note's number is still a word;
the cover's title shows once on the home page; a block of lines in two sizes is a label, not a
heading; a card's bars stay alike, and its headings sit a level under the card's title."""
from __future__ import annotations

from app.render import ai_layout, site, story, web_layout
from app.render.elements import Element

BODY = " ".join(["word"] * 60)


def _para(bid, text, box, bold=False, page=1, runs=None, lst=None):
    return {"id": bid, "type": "paragraph", "runs": runs or ([{"t": text, "b": True}] if bold else [{"t": text}]),
            "source": {"page": page, "bbox": list(box)}, **({"list": lst} if lst is not None else {})}


def _release():
    """A press release's first page: a centred "Media Statement" over a bold date, a centred
    "Highlights" over a left-aligned "Standalone" and its points, a centred "PERFORMANCE
    HIGHLIGHTS¹" (the note's number read with the word as one identifier)."""
    blocks = [
        {"id": "logo", "type": "chart", "source": {"page": 1, "bbox": [370, 23, 427, 89]}},
        _para("ms", "Media Statement", (263, 90, 339, 101), bold=True),
        _para("addr", "ITC Limited Virginia House", (438, 23, 490, 44)),
        _para("date", "", (273, 107, 329, 118), runs=[{"f": "p1f1", "b": True}]),
        _para("hl", "Highlights", (280, 143, 323, 154), bold=True),
        _para("sa", "Standalone", (82, 164, 131, 175), bold=True),
        _para("p1", "• " + BODY, (64, 181, 539, 207), lst=0),
        _para("p2", "• " + BODY, (64, 213, 539, 239), lst=0),
        _para("ph", "", (235, 557, 368, 569), runs=[{"t": "PERFORMANCE ", "b": True}, {"f": "p1f2", "b": True}]),
        _para("p3", "• " + BODY, (64, 581, 539, 607), lst=0),
        _para("p4", BODY, (64, 620, 539, 700)),
    ]
    figures = {"p1f1": {"id": "p1f1", "kind": "date", "raw": "July 31, 2026"},
               "p1f2": {"id": "p1f2", "kind": "identifier", "raw": "HIGHLIGHTS1"}}
    return {"sections": [{"id": "s1", "blocks": blocks}], "figures": figures,
            "pages": [{"page": 1, "width": 595, "height": 842}]}


def test_bold_lines_centred_alone_on_a_page_of_text_are_headings_and_a_left_one_under_them_nests():
    schema = _release()
    got = story.heading_like(schema)
    assert {"ms", "hl", "sa", "ph"} <= got
    assert "date" not in got and "addr" not in got           # a date is a figure; the address stands beside
    assert story.heading_nested(schema, got) == {"sa"}       # "Standalone" under the centred "Highlights"


def test_a_centred_line_with_something_beside_it_or_on_a_slide_is_no_heading():
    schema = _release()
    blocks = schema["sections"][0]["blocks"]
    # a caption in a row: another block at its height
    blocks.insert(5, _para("side", "Kolkata", (450, 92, 520, 100)))
    assert "ms" not in story.heading_like(schema)
    # a slide: its running text spans less than most of the page's width
    schema = _release()
    schema["pages"][0]["width"] = 1400
    assert "ms" not in story.heading_like(schema) and "hl" not in story.heading_like(schema)


def test_a_word_with_its_notes_number_is_a_word_but_a_figure_opening_a_line_is_not():
    schema = _release()
    schema["figures"]["p1f2"]["raw"] = "2024"                 # a year, not a word with a note's number
    assert "ph" not in story.heading_like(schema)
    table = {"id": "t1", "type": "table", "source": {"page": 2, "bbox": [40, 150, 560, 400]}}
    lead = _para("x", "", (40, 130, 200, 142), page=2, runs=[{"f": "p2f1"}, {"t": " Trends"}])
    sch = {"sections": [{"id": "s1", "blocks": [lead, table]}],
           "figures": {"p2f1": {"id": "p2f1", "kind": "identifier", "raw": "Q2FY27"}}}
    assert story.heading_like(sch) == set()


def test_the_cover_title_names_its_section_so_the_home_page_shows_it_once():
    secs = [{"id": "s1", "heading": [{"t": "Shaping the future"}], "heading_text": "Shaping the future",
             "page_title": True, "source": {"page": 1}, "blocks": []}]
    got = site._cover_title(secs, {"n": 1}, {"company": "ITC", "period_label": "Q2 FY25", "report_type": "investor_presentation"})
    assert got and got["id"] == "s1"
    tmpl = (site._ENV.loader.get_source(site._ENV, "web.html")[0])
    # the chapter heading at the home page's start is skipped when the hero already shows it
    assert "cover_title.id == start.id" in tmpl


def _t(i, text, box, size=14.0, bold=True, **meta):
    return Element(i, "text", box, text=text, html=text, size=size, bold=bold, meta=meta)


def test_a_block_in_two_sizes_is_a_label_never_a_heading():
    farmer = _t("t2", "Farmer The Central Figure", (395, 301, 516, 348), size=16, sized=True)
    text = _t("t3", "A line of explanation under it", (395, 360, 516, 372), bold=False)
    secs = [{"type": "heading", "level": 3, "ids": ["t2"]}, {"type": "paragraph", "ids": ["t3"]}]
    got = web_layout.checked_headings(secs, [farmer, text])
    assert got[0]["type"] == "paragraph"
    plain = _t("t2", "Farmer", (395, 301, 516, 330), size=16)
    assert web_layout.checked_headings(secs, [plain, text])[0]["type"] == "heading"


def test_a_cards_bars_stay_alike_and_sit_a_level_under_its_title():
    def bar(box):
        return dict(bg="#002060", bg_box=box)
    els = [_t("c", "DIGITAL", (639, 99, 704, 119), size=20, **bar((484, 95, 859, 120))),
           _t("a", "Crop Advisory & Forums", (665, 145, 846, 163), size=18, **bar((616, 136, 854, 168))),
           _t("a1", "Digital catalogue of live weather updates and success stories", (625, 173, 849, 201), size=13, bold=False),
           _t("b", "Platform: Inputs", (722, 232, 844, 250), size=18, **bar((679, 224, 853, 256))),
           _t("b1", "On-demand service marketplace", (661, 263, 850, 277), size=14),
           _t("d", "Market Linkages", (719, 320, 842, 338), size=18, **bar((678, 311, 851, 343))),
           _t("d1", "Online marketplace for buyers", (669, 347, 844, 378), size=14)]
    flow = [{"type": "heading", "level": 3, "ids": ["a"]}, {"type": "paragraph", "ids": ["a1"]},
            {"type": "heading", "level": 3, "ids": ["b"]}, {"type": "heading", "level": 3, "ids": ["b1"]},
            {"type": "heading", "level": 3, "ids": ["d"]}, {"type": "heading", "level": 3, "ids": ["d1"]}]
    secs = [{"type": "cards", "cards": [{"title": ["c"], "picture": None, "body": [e.id for e in els[1:]], "flow": flow}]}]
    got = web_layout.checked_headings(secs, els)
    kinds = [(s["type"], s["ids"][0]) for s in got[0]["cards"][0]["flow"]]
    # every bar a heading, each line in smaller bold its bar's text: not two bars headings, two labels
    assert kinds == [("heading", "a"), ("paragraph", "a1"), ("heading", "b"), ("paragraph", "b1"),
                     ("heading", "d"), ("paragraph", "d1")]
    html = ai_layout.render(got, els, crop_url=lambda e, *a, **k: "/x.webp", W=960, H=540)
    assert html.count("<h4") == 1 and html.count("<h5") == 3      # the card's title heads its bars
    # a tile's title over a smaller line inside its own box (no bar it stands on) is counted as
    # before: three such on a page are a graphic's labels, all text
    tiles = [_t("x", "Consistently in the Top League", (249, 172, 349, 210), size=20),
             _t("x1", "Profits | Market Cap", (249, 204, 340, 216), size=14),
             _t("y", "World-class Talent", (254, 262, 317, 293), size=20),
             _t("y1", "Global footprint", (254, 296, 317, 306), size=14)]
    flat = [{"type": "heading", "level": 3, "ids": ["x"]}, {"type": "heading", "level": 3, "ids": ["x1"]},
            {"type": "heading", "level": 3, "ids": ["y"]}, {"type": "heading", "level": 3, "ids": ["y1"]}]
    assert [s["type"] for s in web_layout.checked_headings(flat, tiles)] == ["paragraph"] * 4


def test_a_label_on_a_band_tucked_under_its_photos_foot_is_the_photos_text():
    from app.extraction import layout
    from app.extraction.pdf import Word
    from app.extraction.schema_builder import _band_labels
    photo = layout.ChartEl((905, 327, 1151, 504), False, [], [])
    label = layout.TextEl("heading", [[Word("Stewardship", (915, 523, 1005, 541), 1.0, 16.0, True)]], 16.0)
    # the green band drawn first, the photo laid over its top edge (6 pt of it)
    got = _band_labels([photo, label], [(905, 498, 1151, 549)])
    assert got[1].kind == "paragraph"
    # a box starting well up the photo is no band under it: the heading stays
    assert _band_labels([photo, label], [(905, 470, 1151, 549)])[1].kind == "heading"


def test_a_spread_is_read_left_page_first_across_its_fold():
    from app.extraction import layout
    from app.extraction.pdf import PageData, Word

    def line(text, x, y, size=10.0, bold=False):
        ws, out = text.split(), []
        for t in ws:
            w = 0.55 * size * len(t)
            out.append(Word(t, (x, y, x + w, y + size), 1.0, size, bold))
            x += w + 0.3 * size
        return out
    left_title = line("ITC's Corporate Governance Philosophy", 40, 142, 22, True)
    right_head = line("Executive Management", 662, 147, 10, True)
    left_sub = line("Anchored on the values of trusteeship", 40, 170, 14)
    folios = [Word("30", (40, 800, 52, 810), 1.0, 9.0), Word("31", (1140, 800, 1152, 810), 1.0, 9.0)]
    p = PageData(1, 1191, 842, "text_layer", left_title + right_head + left_sub + folios, "")
    excluded = {id(w) for w in folios}
    fold = layout.spread_fold(p, excluded)
    assert fold and abs((fold[0] + fold[2]) / 2 - 595.5) < 0.1
    els = [layout.TextEl("heading", [left_title], 22), layout.TextEl("heading", [right_head], 10),
           layout.TextEl("paragraph", [left_sub], 14)]
    got = layout.spread_order(els, fold, [], [])
    assert [" ".join(w.text for w in e.words)[:8] for e in got] == ["ITC's Co", "Anchored", "Executiv"]
    # one page number, or two that don't follow each other, make no spread
    assert layout.spread_fold(p, {id(folios[0])}) is None
    p2 = PageData(1, 1191, 842, "text_layer", [folios[0], Word("33", (1140, 800, 1152, 810), 1.0, 9.0)], "")
    assert layout.spread_fold(p2, {id(w) for w in p2.words}) is None


def test_a_heading_set_as_its_peers_is_no_subheading_of_the_title_over_it():
    import pymupdf
    from app.extraction.schema_builder import extract
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((40, 70), "About this Report", fontname="hebo", fontsize=28)
    y = 120
    for head in ("Reporting Framework", "Reporting Boundary", "Contact Point"):
        page.insert_text((40, y), head, fontname="hebo", fontsize=14)
        y += 22
        for k in range(5):
            page.insert_text((40, y), f"The report covers the period and the businesses of the company, line {k + 1}.",
                             fontname="helv", fontsize=10)
            y += 14
        y += 20
    meta = {"company_name": "ITC Limited", "report_type": "sustainability_report", "fiscal_year": 2026, "period": "fy",
            "currency": "INR", "reporting_unit": "crore", "fiscal_year_label": "FY26", "filename": "r.pdf"}
    schema, _ = extract(doc.tobytes(), meta)
    heads = [s["heading_text"] for s in schema["sections"]]
    subs = [s.get("subheading_text") for s in schema["sections"]]
    assert "Reporting Framework" in heads and "Reporting Framework" not in subs
