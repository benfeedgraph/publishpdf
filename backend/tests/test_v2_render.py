"""The v2 renderer (app/render/site_v2.py, charts_svg.py, the v2 macros in _document.html/_macros.html)
on hand-made v2 report documents (tests/fixtures/v2, written by build_fixtures.py from the SPEC's
format): every chart kind drawn from its data, tables over pages, lists and paragraphs over pages,
diagrams, images, and the crawlability layer. Pure rendering: no PDF, no model, no database use.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app import validation
from app.render import charts_svg, site, site_v2
from app.render import theme as theming

FIX = Path(__file__).parent / "fixtures" / "v2"
THEME = theming.validate({})
SVG = "{http://www.w3.org/2000/svg}"
O = site.ORIGIN_PLACEHOLDER


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text())


def pictures() -> dict[str, bytes]:
    return {f"images/{p.name}": p.read_bytes() for p in (FIX / "images").glob("*.png")}


@pytest.fixture(scope="module")
def deck():
    return site_v2.normalise(load("deck.json"))


@pytest.fixture(scope="module")
def deck_files():
    return site_v2.render_report_v2(load("deck.json"), theme=THEME, images=pictures())


@pytest.fixture(scope="module")
def stmt_files():
    return site_v2.render_report_v2(load("statements.json"), theme=THEME, images=pictures())


DECK_BASE = "fy2027/q2/investor-presentation/"
STMT_BASE = "fy2026/annual-report/"


def html_pages(files: dict) -> dict[str, str]:
    return {k: v.decode() for k, v in files.items() if k.endswith(".html")}


def charts(doc: dict) -> list[dict]:
    return [b for s in doc["sections"] for b in s["blocks"] if b["type"] == "chart"]


def chart(doc: dict, kind: str) -> dict:
    return next(b for b in charts(doc) if b["chart_kind"] == kind)


def svg_tree(b: dict, doc: dict) -> ET.Element:
    svg = charts_svg.chart_svg(b, doc["figures"], uid=b["id"])
    assert svg is not None, b["chart_kind"]
    return ET.fromstring(str(svg))


def texts(root: ET.Element, cls: str | None = None) -> list[str]:
    out = []
    for t in root.iter(SVG + "text"):
        if cls and cls not in (t.get("class") or "").split():
            continue
        out.append(" ".join(x for x in t.itertext() if x.strip()))     # (a wrapped label's lines, one per <tspan>)
    return out


class _Text(HTMLParser):
    """The text a crawler without JavaScript reads: everything but scripts and styles."""

    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts: list[str] = []
        self.ids: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        for k, v in attrs:
            if k == "id":
                self.ids.append(v)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def parse(h: str) -> _Text:
    p = _Text()
    p.feed(h)
    return p


def jsonld(h: str) -> list[dict]:
    return [json.loads(m.replace("<\\/", "</")) for m in re.findall(r'<script type="application/ld\+json">(.*?)</script>', h, re.S)]


# ------------------------------------------------------------------ charts


def test_every_chart_kind_is_drawn_from_data_or_shown_as_its_picture_and_values(deck, deck_files):
    pages = "".join(html_pages(deck_files).values())
    kinds = {b["chart_kind"] for b in charts(deck)}
    assert set(charts_svg.DRAWN_KINDS) <= kinds          # the fixture has every drawn kind
    for b in charts(deck):
        fig = re.search(rf'<figure class="v2-chart[^"]*" id="{b["id"]}".*?</figure>', pages, re.S).group()
        if b["chart_kind"] in charts_svg.DRAWN_KINDS:
            assert '<svg xmlns="http://www.w3.org/2000/svg" class="v2c' in fig, b["chart_kind"]
            assert "<img" not in fig                      # never a picture of the chart
            assert '<details class="v2-data">' in fig     # values folded under the drawing
        else:
            assert "<svg" not in fig
            assert '<details class="v2-data" open>' in fig    # the values are the content
            if b.get("image"):
                assert f'src="{O}/{DECK_BASE}{b["image"]}"' in fig
                assert DECK_BASE + b["image"] in deck_files       # the PDF's own picture of the chart


def test_svg_is_well_formed_svg_with_title_desc_and_no_bad_numbers(deck):
    for b in charts(deck):
        if b["chart_kind"] not in charts_svg.DRAWN_KINDS:
            continue
        root = svg_tree(b, deck)
        assert root.tag == SVG + "svg" and root.get("role") == "img" and root.get("width") == "100%"
        ids = {e.get("id") for e in root.iter() if e.get("id")}
        assert set(root.get("aria-labelledby").split()) <= ids
        assert root.find(SVG + "title") is not None and root.find(SVG + "desc") is not None
        for e in root.iter():
            for k, v in e.attrib.items():
                assert "nan" not in v.lower() and "inf" not in v.lower(), (b["chart_kind"], k, v)
                if k in ("x", "y", "width", "height", "cx", "cy", "r", "x1", "x2", "y1", "y2"):
                    assert re.fullmatch(r"-?\d+(\.\d+)?%?", v), (b["chart_kind"], k, v)
                    if k in ("width", "height", "r"):
                        assert float(v.rstrip("%")) >= 0
            # colours are the theme's, by class: never a colour of its own in the markup
            assert not any(k in ("fill", "stroke") for k in e.attrib), (b["chart_kind"], e.tag, e.attrib)


def test_every_value_in_the_svg_is_a_figure_printed_exactly_and_labels_come_from_the_data(deck):
    for b in charts(deck):
        if b["chart_kind"] not in charts_svg.DRAWN_KINDS:
            continue
        m = charts_svg.model(b, deck["figures"])
        raws = {c.raw for c in m.cells.values()}
        root = svg_tree(b, deck)
        vals = set(texts(root, "val"))
        assert vals and vals <= raws, (b["chart_kind"], vals - raws)
        # each value printed on the chart is its figure: data-fig, its text exactly the figure's
        for t in root.iter(SVG + "text"):
            if "val" in (t.get("class") or "").split():
                assert deck["figures"][t.get("data-fig")]["raw"] == "".join(t.itertext())
        # bars, lines of one or two series, pies: every value is on the chart
        if b["chart_kind"] != "bar_stacked":
            assert vals == raws, (b["chart_kind"], raws - vals)
        # every word set on the chart is the chart's own: its categories, series, values
        own = " ".join([c["name"] for c in m.cats] + [s["name"] for s in m.series] + list(raws)).split()
        for t in texts(root):
            for w in t.split():
                assert w in own, (b["chart_kind"], w)


def test_gdp_chart_bars_are_to_scale_with_every_value_and_the_title_and_desc_from_the_data(deck):
    b = next(x for x in charts(deck) if charts_svg.plain(x["title"], deck["figures"]) == "Real GDP Growth (%)")
    m = charts_svg.model(b, deck["figures"])
    assert [c["name"] for c in m.cats] == ["World", "US", "Euro Area", "EMDE", "China", "India", "India*"]
    want = {("World", "2025"): "3.5", ("World", "2026"): "3.1", ("US", "2025"): "2.3", ("US", "2026"): "2.3",
            ("Euro Area", "2025"): "1.2", ("Euro Area", "2026"): "1.1", ("EMDE", "2025"): "4.5", ("EMDE", "2026"): "3.7",
            ("China", "2025"): "5.0", ("China", "2026"): "4.5", ("India", "2025"): "7.3", ("India", "2026"): "7.2",
            ("India*", "2026"): "7.8"}
    got = {(m.cats[ci]["name"], m.series[si]["name"]): c.raw for (ci, si), c in m.cells.items()}
    assert got == want
    root = svg_tree(b, deck)
    bars = [r for r in root.iter(SVG + "rect") if "bar" in r.get("class", "")]
    assert len(bars) == 13
    cells = [c for _, c in sorted(m.cells.items())]            # (bars are drawn category by category)
    per = [float(r.get("height")) / c.num for r, c in zip(bars, cells)]
    assert max(per) - min(per) < 0.05 * max(per)          # every bar's length is its value, to scale
    assert root.find(SVG + "title").text == "Real GDP Growth (%)"
    desc = root.find(SVG + "desc").text
    # (no number in <title> or <desc>: one there couldn't be marked as the document's figure)
    assert not any(ch.isdigit() for ch in desc) and "World, US, Euro Area, EMDE, China, India, India*" in desc
    assert "read from the chart image" in desc


def test_negative_values_go_the_other_way_from_zero(deck):
    b = chart(deck, "bar_horizontal")
    root = svg_tree(b, deck)
    base = next(e for e in root.iter(SVG + "line") if "base" in e.get("class", ""))
    zx = float(base.get("x1").rstrip("%"))
    m = charts_svg.model(b, deck["figures"])
    for r, (_, c) in zip(root.iter(SVG + "rect"), sorted(m.cells.items())):
        raw = c.raw
        x, w = float(r.get("x").rstrip("%")), float(r.get("width").rstrip("%"))
        if raw in ("-2.4", "(0.6)"):
            assert abs(x + w - zx) < 0.01 and x < zx
        else:
            assert abs(x - zx) < 0.01
    line = svg_tree(chart(deck, "line"), deck)
    zy = float(next(e for e in line.iter(SVG + "line") if "base" in e.get("class", "")).get("y1"))
    lm = charts_svg.model(chart(deck, "line"), deck["figures"])
    order = [lm.cells[(ci, si)] for si in range(len(lm.series)) for ci in range(len(lm.cats)) if (ci, si) in lm.cells]
    for c, cell in zip(line.iter(SVG + "circle"), order):
        assert (float(c.get("cy")) > zy) == (cell.raw == "-0.8")


def test_values_read_from_the_picture_are_marked(deck, deck_files):
    b = chart(deck, "bar_grouped")
    root = svg_tree(b, deck)
    pic = {"".join(t.itertext()) for t in root.iter(SVG + "text") if "pic" in (t.get("class") or "").split()}
    assert pic == {"3.7", "7.8"}
    page = html_pages(deck_files)[DECK_BASE + "macro-environment/index.html"]
    table = re.search(rf'<table id="{b["id"]}-values".*?</table>', page, re.S).group()
    assert table.count('class="pic-mark"') == 2
    assert "Read from the chart image" in page


def test_combo_chart_line_is_its_own_panel_over_the_bars(deck):
    root = svg_tree(chart(deck, "combo_bar_line"), deck)
    bars = [float(r.get("y")) for r in root.iter(SVG + "rect")]
    marks = [float(c.get("cy")) for c in root.iter(SVG + "circle")]
    assert len(bars) == 5 and len(marks) == 5
    assert max(marks) < min(bars)                         # one scale per panel, never two on one plot


def test_legend_for_two_or_more_series_and_none_for_one(deck, deck_files):
    pages = "".join(html_pages(deck_files).values())
    for b in charts(deck):
        fig = re.search(rf'<figure class="v2-chart[^"]*" id="{b["id"]}".*?</figure>', pages, re.S).group()
        m = charts_svg.model(b, deck["figures"])
        legend = b["chart_kind"] in ("pie", "donut") or (len(m.series) > 1 and b["chart_kind"] in charts_svg.DRAWN_KINDS)
        assert ('class="v2c-legend"' in fig) == legend, b["chart_kind"]


# ------------------------------------------------------------------ tables, lists, paragraphs over pages


def test_table_over_three_pages_is_one_table_with_the_header_repeated_per_page_group(stmt_files):
    page = html_pages(stmt_files)[STMT_BASE + "index.html"]
    tables = re.findall(r'<table id="[^"]+" data-pages="4 5 6"[^>]*>.*?</table>', page, re.S)
    assert len(tables) == 1
    t = tables[0]
    bodies = re.findall(r"<tbody[^>]*>(.*?)</tbody>", t, re.S)
    assert len(bodies) == 3
    head = re.search(r"<thead>(.*?)</thead>", t, re.S).group(1)
    assert "Particulars" in head
    assert "v2-rep-head" not in bodies[0]
    assert 'data-unit="crore"' in t and ">crore<" not in t    # a unit name worked out is data, not text
    assert '<tr class="v2-note-row">' in bodies[1]           # a note under page 5's part ends that part
    for n, body in zip((5, 6), bodies[1:]):
        # each later page's part starts with its header row again, carrying that page's anchor (the
        # harness splits the table there), under a quiet "Page N" marker row
        assert '<tr class="v2-pm-row">' in body and f">Page {n}</span>" in body
        rep = re.search(rf'<tr class="v2-rep-head" id="p{n}">(.*?)</tr>', body, re.S).group(1)
        assert re.sub(r"<[^>]+>", "", rep) == re.sub(r"<[^>]+>", "", head.split("</tr>")[0])
        assert body.index("v2-pm-row") < body.index("v2-rep-head")
        assert re.search(r"<tr[^>]*>", body[body.index(f'id="p{n}"') + 8:]).group() == "<tr>"   # then its rows
    # the table's first page is marked where the table starts, before it
    assert page.index('id="p4"') < page.index(t[:30])
    for raw in ("312.45", "2,841.66", "(41.20)", "3,154.11", "2,900.48"):
        assert f">{raw}</data>" in t


def test_list_over_two_pages_keeps_counting_with_the_page_anchor_on_its_item(stmt_files):
    page = html_pages(stmt_files)[STMT_BASE + "index.html"]
    ol = re.search(r'<ol class="v2-list v2-marked">(.*?)</ol>\s*(?=<p|<figure|<blockquote|</section)', page, re.S).group(1)
    depth, items = 0, []
    for tok in re.split(r"(<li>|</li>)", ol):
        if tok == "<li>":
            depth += 1
            if depth == 1:
                items.append("")
        elif tok == "</li>":
            depth -= 1
        if depth >= 1 and tok != "<li>":
            items[-1] += tok
    assert len(items) == 5                                # 1-4 and 6; 5 is nested under 4
    assert '<span class="pa" id="p2"></span>' in items[3]
    assert '<ul class="v2-list v2-marked">' in items[3]
    # the numbers are the PDF's own marks, as printed
    assert re.search(r'<span class="v2-li-m"><data value="4" data-fig="[^"]+">4</data>\.</span>', items[3])
    assert page.count('id="p2"') == 1


def test_paragraph_cut_at_a_page_end_is_one_paragraph_with_the_page_anchor_at_the_break(stmt_files):
    page = html_pages(stmt_files)[STMT_BASE + "index.html"]
    p = re.search(r"<p>Revenue is recognised.*?</p>", page, re.S).group()
    assert '<span class="pa" id="p3"></span>' in p
    assert p.index("control passes") < p.index('id="p3"') < p.index("when the goods are loaded")
    assert page.count('id="p3"') == 1


def test_every_pdf_page_has_exactly_one_anchor_where_it_starts(deck_files, stmt_files):
    ids = Counter(i for h in html_pages(deck_files).values() for i in parse(h).ids if re.fullmatch(r"p\d+", i))
    assert ids == Counter({f"p{n}": 1 for n in range(1, 15)})
    page = html_pages(stmt_files)[STMT_BASE + "index.html"]
    ids = Counter(i for i in parse(page).ids if re.fullmatch(r"p\d+", i))
    assert ids == Counter({f"p{n}": 1 for n in range(1, 7)})
    # page 6 starts inside the table; the section that begins further down it shows a marker, no anchor
    sec = re.search(r'<section id="events-after-the-reporting-period".*?</section>', page, re.S).group()
    assert '>Page 6</p>' in sec and 'id="p6"' not in sec


# ------------------------------------------------------------------ diagrams, images, tiles, layout


def test_diagrams_are_steps_or_boxes_in_reading_order(deck, stmt_files, deck_files):
    page = html_pages(deck_files)[DECK_BASE + "creating-value/index.html"]
    steps = re.search(r'<ol class="v2-steps">(.*?)</ol>', page, re.S).group(1)
    order = [steps.index(w) for w in ("Sourcing", "Manufacturing", "Distribution", "Consumers")]
    assert order == sorted(order)
    assert 'class="v2-edges"' not in page                 # a plain chain of steps needs no list of links
    boxes = re.search(r'<figure class="v2-diagram v2-d-framework_boxes".*?</figure>', page, re.S).group()
    assert boxes.count('<li class="v2-box">') == 3
    hub = re.search(r'<figure class="v2-diagram v2-d-hub_and_spoke".*?</figure>', html_pages(stmt_files)[STMT_BASE + "index.html"], re.S).group()
    assert '<li class="v2-box v2-hub">' in hub and hub.index("Risk Management Committee") < hub.index("Market risk")


def test_images_are_the_pdfs_own_files_with_alt_from_the_page(deck_files):
    pages = "".join(html_pages(deck_files).values())
    for key, alt in (("images/p1-i1.png", "Packaging line in the company's main plant"), ("images/p14-i3.png", "Farmers at a collection centre")):
        assert (DECK_BASE + key) in deck_files
        assert f'src="{O}/{DECK_BASE}{key}" alt="{alt.replace(chr(39), "&#39;")}"' in pages
    assert '<div class="v2-gallery v2-g-logo">' in pages     # two logos side by side: one row


def test_no_cut_outs_no_positioned_overlays_no_white_boxes(deck_files, stmt_files):
    for h in list(html_pages(deck_files).values()) + list(html_pages(stmt_files).values()):
        body = h.split("<body", 1)[1]
        for bad in ('class="rf-vis', 'class="part', 'class="part-t', 'class="w"', "web-vis", "designed_page", "ai-page"):
            assert bad not in body, bad
        for style in re.findall(r'style="([^"]*)"', body):
            assert "position" not in style and "left:" not in style and "top:" not in style, style
    css = site_v2.V2_CSS.lower()
    assert not re.search(r"#fff(fff)?\b|:\s*white\b|position:\s*absolute", css)


def test_headings_follow_the_page(deck_files, stmt_files):
    p = html_pages(deck_files)[DECK_BASE + "macro-environment/index.html"]
    # a divider with nothing under its title opens the next section's web page
    assert re.search(r'<h1 class="web-sec-title"[^>]*>Macro environment</h1>', p)
    assert re.search(r'<h2 id="global-growth[^"]*-h" class="v2-sec-h">Global Growth moderating', p)
    s = html_pages(stmt_files)[STMT_BASE + "index.html"]
    assert '<h2 id="material-accounting-policies-h" class="v2-sec-h">' in s
    assert re.search(r'<h3 class="v2-h" id="[^"]+">Basis of preparation</h3>', s)
    assert s.count("<h1") == 1


def test_theme_colours_drive_the_charts(deck_files):
    h = html_pages(deck_files)[DECK_BASE + "segment-revenue/index.html"]
    assert f"--ch-0:{THEME['colors']['primary']};" in h and f"--ch-2:{THEME['colors']['secondary']};" in h
    other = theming.validate({"colors": {"primary": "#0B6E4F", "secondary": "#F2A541"}})
    h2 = site_v2.render_report_v2(load("deck.json"), theme=other)[DECK_BASE + "segment-revenue/index.html"].decode()
    assert "--ch-0:#0B6E4F;" in h2 and "--ch-2:#F2A541;" in h2


# ------------------------------------------------------------------ crawlability


def test_js_off_text_holds_every_number_of_the_document(deck, deck_files, stmt_files):
    for name, files in (("deck.json", deck_files), ("statements.json", stmt_files)):
        doc = load(name)
        text = " ".join(" ".join(parse(h).parts) for h in html_pages(files).values())
        missing = [f["raw"] for f in doc["figures"].values() if f["raw"] not in text]
        assert not missing, (name, missing)


def test_each_section_page_has_its_title_description_canonical_and_jsonld(deck, deck_files):
    pages = html_pages(deck_files)
    sec_pages = [k for k in pages if k != DECK_BASE + "index.html"]
    assert len(sec_pages) == 12                           # 13 topics after the cover, the divider joined to the next
    for k in sec_pages:
        h = pages[k]
        slug = k[len(DECK_BASE):-len("/index.html")]
        assert f'<link rel="canonical" href="{O}/{DECK_BASE}{slug}/">' in h
        title = re.search(r"<title>(.*?)</title>", h).group(1)
        assert title.endswith("· Q2 FY27 Investor Presentation · Sample Industries Limited")
        assert re.search(r'<meta name="description" content="[^"]{20,}">', h)          # (its own words: test_v2_crawl)
        graph = jsonld(h)[0]["@graph"]
        types = Counter(n["@type"] for n in graph)
        assert types["WebPage"] == 1 and types["Report"] == 1
        web = next(n for n in graph if n["@type"] == "WebPage")
        assert web["url"] == f"{O}/{DECK_BASE}{slug}/"


def test_every_chart_and_table_has_a_dataset_whose_url_is_an_anchor_on_that_page(deck, deck_files, stmt_files):
    for name, files, base in (("deck.json", deck_files, DECK_BASE), ("statements.json", stmt_files, STMT_BASE)):
        doc = site_v2.normalise(load(name))
        want = {b["id"] for s in doc["sections"] for b in s["blocks"] if b["type"] in ("chart", "table")}
        pages = html_pages(files)
        got = set()
        for k, h in pages.items():
            for d in (n for g in jsonld(h) for n in g["@graph"] if n["@type"] == "Dataset"):
                url = d["url"]
                assert url.startswith(f"{O}/{base}")
                path, frag = url[len(O) + 1:].split("#")
                target = pages[path + "index.html"]
                assert path + "index.html" == k                    # the Dataset is on the page that shows it
                assert frag in parse(target).ids
                csv_key = d["distribution"][0]["contentUrl"][len(O) + 1:]
                assert csv_key in files
                got.add(frag)
        assert got == want, name


def test_report_md_has_charts_as_fenced_data_blocks_and_tables(deck, deck_files, stmt_files):
    md = deck_files[DECK_BASE + "report.md"].decode()
    blocks = re.findall(r"```chart\n(.*?)\n```", md, re.S)
    assert len(blocks) == len(charts(deck))
    gdp = next(json.loads(x) for x in blocks if json.loads(x)["title"] == "Real GDP Growth (%)")
    assert gdp["type"] == "bar_grouped" and gdp["series"] == ["2025", "2026"]
    assert gdp["points"][0] == {"label": "World", "2025": "3.5", "2026": "3.1"}
    assert gdp["points"][-1] == {"label": "India*", "2026": "7.8", "read_from_image": ["2026"]}
    smd = stmt_files[STMT_BASE + "report.md"].decode()
    assert "| Secured, considered good | 312.45 | 298.10 |" in smd
    assert smd.count("| Particulars |") == 1                # one table, its header once
    assert "4. Share-based payments" in smd and "6. Assets held for sale" in smd


def test_sitemap_lists_every_section_page(deck_files):
    pages = site_v2.section_pages(deck_files, "/" + DECK_BASE)
    xml = site._sitemap([{"base": "/" + DECK_BASE, "lastmod": None, "section_pages": pages}])
    for k in html_pages(deck_files):
        assert f"<loc>{O}/{k[:-len('index.html')]}</loc>" in xml


def test_chart_and_table_csvs_hold_the_printed_values(deck, deck_files, stmt_files):
    b = chart(deck, "bar_grouped")
    csv_text = deck_files[DECK_BASE + f"data/{b['id']}.csv"].decode()
    assert "India*,2026,7.8,chart image,4" in csv_text and "World,2025,3.5,pdf text,4" in csv_text
    stmt = site_v2.normalise(load("statements.json"))
    t = next(b for s in stmt["sections"] for b in s["blocks"] if b["type"] == "table")
    rows = stmt_files[STMT_BASE + f"data/{t['id']}.csv"].decode().splitlines()
    assert rows[0].startswith("Particulars,") and len(rows) == 1 + 7


# ------------------------------------------------------------------ assemble.py's own output


def test_the_assemble_demo_document_renders_whole():
    """assembled_demo.json: app/v2/assemble.py's output for its demo pages (local/v2-assemble 09a51bc):
    a paragraph and a numbered list carried over pages, a chart with a value read from its picture
    and its source line on the next page, a table over three pages (header printed again, then not),
    and a page shared by two topics."""
    doc = load("assembled_demo.json")
    files = site_v2.render_report_v2(doc, theme=THEME)
    page = "".join(html_pages(files).values())         # (eight pages: a web page per topic)
    p = parse(page)
    assert Counter(i for i in p.ids if re.fullmatch(r"p\d+", i)) == Counter({f"p{n}": 1 for n in range(1, 9)})
    text = " ".join(p.parts)
    assert not [f["raw"] for f in doc["figures"].values() if f["raw"] not in text]
    chart_fig = re.search(r'<figure class="v2-chart" id="s1b7".*?</figure>', page, re.S).group()
    assert '<svg xmlns="http://www.w3.org/2000/svg" class="v2c v2c-bar_vertical"' in chart_fig
    assert chart_fig.count('class="pic-mark"') == 1 and re.search(r'<span class="pa" id="p4"></span>(<em>)?Source:', chart_fig)
    t = re.search(r'<table id="s2b11".*?</table>', page, re.S).group()
    assert len(re.findall(r"<tbody", t)) == 3 and t.count('class="v2-rep-head"') == 2
    assert '<span class="pa" id="p2"></span>' in re.search(r"<p>Revenue for the year.*?</p>", page, re.S).group()


# ------------------------------------------------------------------ the site's own page checks


@pytest.mark.parametrize("name", ["deck.json", "statements.json", "assembled_demo.json"])
def test_the_rendered_bundle_passes_the_sites_page_checks(name):
    """validation.check_bundle: every number on a page sits in an element marking it as the
    document's figure, with exactly its printed text; no number in titles, descriptions, alt text,
    structured data or report.md that isn't a figure or a report label."""
    doc = load(name)
    files = site_v2.render_report_v2(doc, theme=THEME, images=pictures())
    issues = validation.check_bundle(doc, files)
    assert not issues, [(i.message, i.actual) for i in issues[:8]]


def test_a_later_page_that_prints_the_tables_caption_again_starts_its_part_with_it():
    # "9. Investments (Contd.)" printed again over page 5's part: page 5's anchor sits on that
    # caption row, so the page's region starts with its own caption, then its repeated header
    doc = load("statements.json")
    tbl = next(b for s in doc["sections"] for b in s["blocks"] if b["id"] == "s2b12")
    tbl["page_groups"][1]["caption"] = {"runs": [{"t": "Investments (Contd.)"}], "ids": []}
    page = html_pages(site_v2.render_report_v2(doc, theme=THEME, images=pictures()))[STMT_BASE + "index.html"]
    body = re.findall(r"<tbody[^>]*>(.*?)</tbody>", re.search(r'<table id="s2b12".*?</table>', page, re.S).group(), re.S)[1]
    row = re.search(r'<tr class="v2-pm-row" id="p5">(.*?)</tr>', body, re.S).group(1)
    assert "Investments (Contd.)" in row and ">Page 5</span>" in row
    assert '<tr class="v2-rep-head">' in body and 'v2-rep-head" id="p5"' not in body
    assert body.count('id="p5"') == 1


def test_a_pages_repeated_lines_are_shown_on_that_page_and_its_running_furniture_never():
    # a continued table's "(Contd.)" title riding on its page's marker (and a paragraph's, and a
    # page marker block's) is shown on that page, as printed, at the marker; a running line riding
    # with it (chrome: the report's name over every page) is page furniture and stays out
    doc = load("statements.json")
    blocks = [b for s in doc["sections"] for b in s["blocks"]]
    g = next(b for b in blocks if b["id"] == "s2b12")["page_groups"][1]
    g["page_start"] = {**g["page_start"], "repeats": [{"runs": [{"t": "9. Investments (Contd.)"}], "ids": []},
                                                      {"runs": [{"t": "RUNNING FURNITURE"}], "ids": [], "chrome": True}]}
    para = next(b for b in blocks if b["id"] == "s1b5")
    para["breaks"] = [{**para["breaks"][0], "repeats": [{"runs": [{"t": "1. Accounting Policies (Contd.)"}], "ids": []}]}]
    pm = next(b for b in blocks if b["type"] == "page_marker" and b.get("page") == 6)
    pm["repeats"] = [{"runs": [{"t": "12. Events (Contd.)"}], "ids": []}]
    page = html_pages(site_v2.render_report_v2(doc, theme=THEME, images=pictures()))[STMT_BASE + "index.html"]
    body = re.findall(r"<tbody[^>]*>(.*?)</tbody>", re.search(r'<table id="s2b12".*?</table>', page, re.S).group(), re.S)[1]
    row = re.search(r'<tr class="v2-pm-row" id="p5">(.*?)</tr>', body, re.S).group(1)
    assert ">Page 5</span>" in row and "9. Investments (Contd.)" in row and "RUNNING FURNITURE" not in page
    assert '<tr class="v2-rep-head">' in body and body.count('id="p5"') == 1
    p = re.search(r"<p>Revenue is recognised.*?</p>", page, re.S).group()
    assert p.index('id="p3"') < p.index("1. Accounting Policies (Contd.)") < p.index("when the goods are loaded")
    assert re.search(r">Page 6 <span class=\"v2-pm-t\">12\. Events \(Contd\.\)</span></p>", page)


def test_a_diagram_shown_as_boxes_never_shows_its_nodes_words_twice():
    # an org chart whose links aren't a plain chain: the links name their ends for screen readers
    # only (the boxes already show those words); a link's own label stays visible
    doc = load("deck.json")
    d = next(b for s in doc["sections"] for b in s["blocks"] if b["type"] == "diagram" and b.get("diagram_kind") == "framework_boxes")
    n = len(d["nodes"])
    d["edges"] = [{"from": 0, "to": n - 1}, {"from": n - 1, "to": 0, "label": [{"t": "reports back"}]}]
    page = "".join(html_pages(site_v2.render_report_v2(doc, theme=THEME, images=pictures())).values())
    fig = re.search(rf'<figure class="v2-diagram[^"]*" id="{d["id"]}".*?</figure>', page, re.S).group()
    edges = re.search(r'<ul class="v2-edges[^"]*">(.*?)</ul>', fig, re.S).group(1)
    shown = re.sub(r'<(li|span) class="sr-only">.*?</\1>', "", edges, flags=re.S)
    assert "reports back" in shown
    assert re.sub(r"<[^>]+>|\s|:", "", shown) == "reportsback"


def test_an_image_block_of_several_pictures_is_one_figure_laid_out_as_printed():
    """A product photo with its brand's logo badge and their caption (one image block, two pictures):
    one <figure>, the pictures in one SVG at their places relative to each other, then the caption."""
    doc = load("deck.json")
    s = next(x for x in doc["sections"] if x["heading_text"] == "Creating value")
    b = next(x for x in s["blocks"] if x["type"] == "image" and x.get("caption"))
    b["images"] = [{"id": "p14-i8", "file": "p14-i3.png", "xref": 9, "bbox": [100, 200, 300, 330]},
                   {"id": "p14-i9", "file": "p14-i1.png", "xref": 7, "bbox": [260, 190, 320, 214]}]
    files = site_v2.render_report_v2(doc, theme=THEME, images=pictures())
    page = html_pages(files)[DECK_BASE + "creating-value/index.html"]
    fig = re.search(rf'<figure class="v2-img v2-img-photo v2-img-group" id="{b["id"]}">.*?</figure>', page, re.S).group()
    root = ET.fromstring(re.search(r"<svg\b.*?</svg>", fig, re.S).group())
    assert root.get("viewBox") == "0 0 220 140"
    imgs = [(e.get("x"), e.get("y"), e.get("width"), e.get("height")) for e in root.iter(SVG + "image")]
    assert imgs == [("0", "10", "200", "130"), ("160", "0", "60", "24")]       # the badge over the photo's corner
    assert root.find(SVG + "title").text == "Farmers at a collection centre"
    assert fig.index("</svg>") < fig.index("<figcaption>A collection centre run with farmer producer groups</figcaption>")
    assert not validation.check_bundle(doc, files)


def test_blocks_taken_into_a_unit_that_isnt_cut_show_as_themselves():
    # a unit's cut can fail (an empty shell, nothing left to cut): the blocks it took in come back
    # in their places, never nothing; with the cut made, they stay in it and nowhere else
    doc = load("deck.json")
    s0 = next(s for s in doc["sections"] if sum(b["type"] != "page_marker" for b in s["blocks"]) >= 3)
    content = [b for b in s0["blocks"] if b["type"] != "page_marker"]
    lead, took = content[0], content[1:3]
    for b in took:
        b["taken_into"] = lead["id"]
    order = [b["id"] for b in s0["blocks"]]
    for cut in (False, True):
        n = site_v2.normalise(doc)
        s = next(x for x in n["sections"] if x["id"] == s0["id"])
        assert not {b["id"] for b in took} & {b["id"] for b in s["blocks"]}
        if cut:
            next(b for b in s["blocks"] if b["id"] == lead["id"])["cutout"] = {"svg": "", "kind": "svg"}
        back = site_v2.release_taken(n)
        ids = [b["id"] for b in s["blocks"]]
        if cut:
            assert back == [] and not {b["id"] for b in took} & set(ids)
        else:
            assert sorted(back) == sorted(b["id"] for b in took)
            assert [i for i in order if i in ids] == ids            # back in their own places
            planned = [x["id"] for it in s["plan"] for x in ([it["b"]] if it.get("b") else []) + (it.get("gallery") or [])[1:]]
            assert all(b["id"] in planned for b in took)            # and in the reading plan the page is drawn from
            assert [i for i in ids if i in planned] == [i for i in planned if i in ids]


def test_a_photo_block_with_words_on_its_caption_box_is_cut_whole():
    # a photo, and under it a brown caption box (a picture) with the block's words printed on it:
    # the block is cut as printed, so the box never shows bare beside its words; a photo with its
    # caption printed beside it (no words on any of its pictures) stays the PDF's own picture
    from app.render import cutouts
    P = cutouts.Piece
    page = [P("p8-i1", "image", (50, 200, 195, 390), {}), P("p8-i2", "image", (50, 392, 195, 540), {}),
            P("p8-t2", "text", (60, 400, 180, 412), {"text": "Water positive for"}),
            P("p8-t9", "text", (220, 400, 300, 412), {"text": "Caption beside"})]
    assert site_v2._words_on_own_picture({"ids": ["p8-i1", "p8-i2", "p8-t2"]}, page)
    assert not site_v2._words_on_own_picture({"ids": ["p8-i1", "p8-t9"]}, page)
    assert not site_v2._words_on_own_picture({"ids": ["p8-i1", "p8-i2", "p8-t9"]}, page)


def test_a_block_whose_cut_is_refused_shows_as_itself(monkeypatch):
    # the cut module can refuse a unit (a shell, nothing worth cutting): the block then shows as
    # itself — here a picture and its caption — and is never marked empty (which shows nothing)
    import pymupdf
    from app.render import cutouts
    doc = site_v2.normalise(load("deck.json"))
    b = next(x for s in doc["sections"] for x in s["blocks"] if x["type"] == "image")
    n = site_v2._page_of(b) or 1
    word = cutouts.Piece("pX-t1", "text", (10, 10, 80, 20), {"text": "The No. 1 brand"})
    units = {b["id"]: {"page": n, "own": [word], "others": []}}
    monkeypatch.setattr(cutouts, "cut", lambda *a, **k: None)
    pdf = pymupdf.open()
    for _ in range(n):
        pdf.new_page()
    site_v2.make_cuts(doc, units, pdf.tobytes(), text_as_path=True)
    assert not b.get("cut_empty") and not b.get("cutout")


def test_a_tiles_value_label_and_change_read_as_separate_words(deck_files):
    # (the Morgan deck's p25: a tile's "4 million" and "Globally Recognized e-Choupal Platform" read
    # "millionGlobally" in the page's text, though the tile shows them on lines of their own: the
    # page's text check counted both words lost, and so does any reader of the page's text)
    class Text(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.parts: list[str] = []

        def handle_data(self, data: str) -> None:
            self.parts.append(data)
    pages = [h for h in html_pages(deck_files).values() if "v2-kpi-l" in h]
    assert pages
    for h in pages:
        assert not re.search(r'</span><span class="v2-kpi-[lc]"', h)
    texts = []
    for h in pages:
        p = Text()
        p.feed(h)
        texts.append("".join(p.parts))
    assert any(re.search(r"cr\s+Gross Revenue\s+\+", t) for t in texts)
