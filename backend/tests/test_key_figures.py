"""The "Key figures" strip on a report's front page (site.key_figures): the report's own headline
numbers, chosen from the PDF's structure only.

- a number set far larger than the body text, with a short label right over, under or beside it,
  is a key figure; a label goes to the value it is set closest to;
- a number at body size, a sentence holding a number, or a large number with no words naming it
  is not one; at most two a page, the largest first;
- a value set with its name in one line ("150+ Hotels") takes those words as its label; words
  just after a value that also has a label over it finish the value ("29" "hotels in 24 months");
- rendered: values are the page's verified figures (<data data-fig>), each item links to its
  page's anchor, the strip's own words are site chrome, and the rendered-page check passes;
  a report with no such numbers shows no strip.
"""
from __future__ import annotations

import re

import pymupdf

from app import validation
from app.extraction import schema_builder
from app.render import site
from app.render import theme as theming
from app.render.elements import Element

BODY = 12.0
FIGS = {"f1": {"id": "f1", "kind": "number", "raw": "4452", "value": 4452},
        "f2": {"id": "f2", "kind": "number", "raw": "511", "value": 511},
        "f3": {"id": "f3", "kind": "number", "raw": "96", "value": 96},
        "f4": {"id": "f4", "kind": "identifier", "raw": "150+", "value": None},
        "f5": {"id": "f5", "kind": "number", "raw": "4,000", "value": 4000},
        "f6": {"id": "f6", "kind": "number", "raw": "29", "value": 29},
        "f7": {"id": "f7", "kind": "number", "raw": "24", "value": 24},
        "f8": {"id": "f8", "kind": "percent", "raw": "+78%", "value": 78}}


def fig(fid: str) -> str:
    f = FIGS[fid]
    return f'<data value="{f["value"]}" data-fig="{fid}">{f["raw"]}</data>' if f["value"] is not None \
        else f'<span data-fig="{fid}">{f["raw"]}</span>'


def text(i, box, words, size, html_=None):
    return Element(i, "text", box, text=words, html=html_ if html_ is not None else words, size=size, safe=True)


def picked(els, stats=()):
    return [(re.sub(r"<[^>]+>", "", k["value"]), re.sub(r"<[^>]+>", "", k["label"]))
            for k in site._page_key_figures(els, FIGS, BODY, list(stats), 2)]


def test_a_large_number_takes_the_label_set_closest_to_it():
    """Two KPI tiles one under the other ("Segment Revenue" over "4452 cr.", "Segment Results" over
    "511 cr."): the second label is under the first value too, but closer to its own."""
    els = [text("t1", (20, 100, 200, 120), "Segment Revenue", 20),
           text("t2", (20, 124, 160, 160), "4452 cr.", 32, fig("f1") + " cr."),
           text("t3", (20, 172, 200, 192), "Segment Results", 20),
           text("t4", (20, 196, 160, 232), "511 cr.", 32, fig("f2") + " cr."),
           text("t5", (300, 100, 900, 116), "Our business grew 96 per cent this quarter.", BODY,
                "Our business grew " + fig("f3") + " per cent this quarter.")]
    assert picked(els) == [("4452 cr.", "Segment Revenue"), ("511 cr.", "Segment Results")]


def test_a_body_size_number_a_sentence_or_an_unnamed_number_is_no_key_figure():
    els = [text("t1", (20, 100, 200, 116), "Revenue", BODY),
           text("t2", (20, 118, 120, 134), "96", BODY, fig("f3")),                     # body size
           text("t3", (300, 100, 700, 130), "Onboarding 4,000 FPOs", 28,               # a sentence
                "Onboarding " + fig("f5") + " FPOs"),
           text("t4", (300, 135, 700, 150), "and reaching farmers across the country", 12),
           text("t5", (20, 300, 160, 340), "4452", 36, fig("f1"))]                       # nothing names it
    assert picked(els) == []


def test_a_value_with_its_name_in_one_line_and_a_value_finished_beside_it():
    els = [text("t1", (20, 100, 200, 150), "150+ Hotels", 12, fig("f4") + " Hotels"),
           text("t2", (300, 100, 345, 112), "Openings", 8),
           text("t3", (300, 100, 345, 160), "29", 36, fig("f6")),
           text("t4", (348, 118, 420, 140), "hotels in 24 months", 8, "hotels in " + fig("f7") + " months")]
    spans = [((20, 100, 80, 135), 30.0), ((300, 100, 345, 160), 36.0)]       # "150+" is set at 30pt
    got = [(re.sub(r"<[^>]+>", "", k["value"]), re.sub(r"<[^>]+>", "", k["label"]))
           for k in site._page_key_figures(els, FIGS, BODY, [], 2, spans)]
    assert got == [("29 hotels in 24 months", "Openings"), ("150+", "Hotels")]


def test_a_label_and_its_value_in_one_line_of_text():
    """A highlight line set large ("Gross Revenue: +78%"): the words before the number name it."""
    els = [text("t1", (20, 100, 400, 130), "Gross Revenue: +78%", 28, "Gross Revenue: " + fig("f8"))]
    assert picked(els) == [("+78%", "Gross Revenue")]


def test_a_figure_inside_a_running_sentence_is_no_key_figure():
    """"…over 1.2 million acres of land, equivalent to" / "3X ITC's Net Water Consumption": the
    figure is the sentence's next word, and the words beside it name only the sentence's end — no
    key figure. The same figure under a label of its own still is one."""
    figs = {**FIGS, "f9": {"id": "f9", "kind": "multiple", "raw": "3X", "value": 3}}
    three = '<data value="3" data-fig="f9">3X</data>'
    run_on = [text("t1", (20, 70, 200, 97), "over acres of land, equivalent to", 12),
              text("t2", (20, 110, 60, 140), "3X", 24, three),
              text("t3", (66, 110, 200, 140), "ITC's Net Water Consumption", 12)]
    run_on[0].lines = 2
    got = [(re.sub(r"<[^>]+>", "", k["value"]), re.sub(r"<[^>]+>", "", k["label"]))
           for k in site._page_key_figures(run_on, figs, BODY, [], 2)]
    assert got == []
    titled = [text("t1", (20, 70, 200, 97), "Water Productivity", 12),
              text("t2", (20, 110, 60, 140), "3X", 24, three),
              text("t3", (66, 110, 200, 140), "ITC's Net Water Consumption", 12)]
    got = [(re.sub(r"<[^>]+>", "", k["value"]), re.sub(r"<[^>]+>", "", k["label"]))
           for k in site._page_key_figures(titled, figs, BODY, [], 2)]
    assert got and got[0][0].startswith("3X")


def test_a_direction_mark_stays_with_its_number():
    h = '<data value="3016" data-fig="f1">3016</data> cr. <span class="dir" data-pc="#00b050">▲</span> <strong>35.9%</strong>'
    assert site._mark_with_number(h).endswith('▲</span>&nbsp;<strong>35.9%</strong>')


def test_at_most_two_a_page_largest_first():
    els = []
    for k, (fid, size) in enumerate([("f3", 20), ("f1", 40), ("f2", 30)]):
        x = 20 + 300 * k
        els += [text(f"l{k}", (x, 100, x + 200, 116), f"Label number {'abc'[k]}", 12),
                text(f"v{k}", (x, 118, x + 120, 118 + size), FIGS[fid]["raw"], size, fig(fid))]
    assert [v for v, _ in picked(els)] == ["4452", "511"]


# ---- rendered once, from a PDF built here ---------------------------------------------------
META = {"company_name": "Acme Industries", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore"}
PROSE = ["Our business grew across every region this quarter, led by strong demand in all markets.",
         "Margins improved as input costs eased and efficiency programmes delivered their savings.",
         "We continued to invest in brands, distribution and new product development this year."]


def _deck(kpi: bool) -> bytes:
    doc = pymupdf.open()
    for n, title in enumerate(["Business Review", "Agri Business", "Outlook"], start=1):
        p = doc.new_page(width=960, height=540)
        p.insert_text((40, 50), title, fontname="hebo", fontsize=24)
        y = 100
        for line in PROSE * 3:
            p.insert_text((420 if n == 2 else 40, y), line, fontname="helv", fontsize=12)
            y += 18
        if kpi and n == 2:
            p.insert_text((40, 110), "Segment Revenue", fontname="hebo", fontsize=20)
            p.insert_text((40, 150), "4452 cr.", fontname="hebo", fontsize=36)
    data = doc.tobytes()
    doc.close()
    return data


def _home(files: dict) -> str:
    return next(v.decode() for k, v in files.items() if k.endswith("index.html") and 'class="web-hero"' in v.decode())


def test_the_strip_shows_the_pdfs_own_value_and_label_linking_to_its_page():
    pdf = _deck(kpi=True)
    schema, _ = schema_builder.extract(pdf, META, llm=None)
    files = site.render_report(schema, theme=theming.validate({}), disclaimer=None, pdf_bytes=pdf)
    home = _home(files)
    strip = re.search(r'<section class="web-keyfigs".*?</section>', home, re.S)
    assert strip, "no key figures strip"
    s = strip.group(0)
    assert '<h2 id="web-keyfigs-h" data-nocheck="nav">Key figures</h2>' in s
    items = re.findall(r'<li><a href="([^"]+)"><span class="kf-value">(.*?)</span><span class="kf-label">(.*?)</span>', s)
    assert len(items) == 1
    href, value, label = items[0]
    assert href.endswith("#p2") and 'id="p2"' in "".join(v.decode() for k, v in files.items() if k.endswith(".html"))
    fid = re.search(r'data-fig="([^"]+)"', value).group(1)
    assert schema["figures"][fid]["raw"] == "4452" and re.sub(r"<[^>]+>", "", value).strip() == "4452 cr."
    assert label == "<strong>Segment Revenue</strong>"           # set bold in the PDF (Helvetica-Bold): bold
    assert "Agri Business" in s                                   # the page's own title says whose figure
    # the strip comes under the cover band, before the report's first section
    assert home.index('class="web-hero"') < home.index('class="web-keyfigs"') < home.index('class="doc-sec')
    assert validation.check_rendered_html(schema, home, "index.html") == []


def test_a_report_with_no_headline_numbers_shows_no_strip():
    pdf = _deck(kpi=False)
    schema, _ = schema_builder.extract(pdf, META, llm=None)
    files = site.render_report(schema, theme=theming.validate({}), disclaimer=None, pdf_bytes=pdf)
    assert 'class="web-keyfigs"' not in _home(files)
