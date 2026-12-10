"""Deck charts (B): sibling charts under one title shown as one group, the slides' template picture kept
out of cuts and picture groups, and every cut diagram's parts as real text beside its picture."""

from __future__ import annotations

import re

import pymupdf

from app.render import cutouts, site_v2
from app.render import theme as theming
from app.v2 import build as bd
from app.v2.assemble import assemble
from app.v2.run_assemble import attach_words

THEME = theming.validate({})
META = {"company_name": "Sample Co", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
        "currency": "INR", "reporting_unit": "crore"}
P = cutouts.Piece


def _pieces(data: bytes) -> list[dict]:
    from app.v2 import pieces as pc
    return [bd._for_assemble(pg) for pg in pc.pieces(data)]


def _text(b: dict, figures: dict) -> str:
    out = ""
    for r in b.get("runs") or []:
        out += r["t"] if "t" in r else str(figures.get(r.get("f"), {}).get("raw", ""))
    return out


# ------------------------------------------------------------------ chart groups

NAMES = ("Alpha", "Beta", "Gamma", "Delta")


def _group_pdf() -> bytes:
    """A slide of four small bar charts side by side, each with its own name, under one title printed
    over the first two ("Market size potential by illustrative category"), the unit "(Rs cr.)" at the
    title line's far end (jpm p11's "Market Size potential : Illustrative Categories" and "(₹ cr.)"), a
    word under each chart."""
    d = pymupdf.open()
    pg = d.new_page(width=600, height=300)
    pg.insert_text((20, 30), "Category outlook", fontsize=16)
    pg.insert_text((20, 70), "Market size potential by illustrative category", fontsize=12)
    pg.insert_text((540, 70), "(Rs cr.)", fontsize=8)
    for k, name in enumerate(NAMES):
        x0 = 20 + k * 145
        pg.insert_text((x0, 100), name, fontsize=9)
        for j, (h, cat) in enumerate(((30, "2020"), (50, "2025"), (70, "2030"))):
            x = x0 + 10 + j * 40
            sh = pg.new_shape()
            sh.draw_rect(pymupdf.Rect(x, 200 - h, x + 25, 200))
            sh.finish(color=None, fill=(0.2 + 0.2 * k, 0.4, 0.7))
            sh.commit()
            pg.insert_text((x + 4, 197 - h), str(h + k), fontsize=8)
            pg.insert_text((x, 212), cat, fontsize=7)
        pg.insert_text((x0 + 10, 226), "Estimates", fontsize=7)       # (a word of each chart's own, under it)
    return d.tobytes()


def _group_build(untitled=()):
    """The group slide built; the charts numbered in `untitled` printed with their name read as a
    word of the chart (a label under it, as jpm p6's "Q1"), no title of their own."""
    data = _group_pdf()
    shown = _pieces(data)
    attach_words(data, shown)
    page = shown[0]
    ids = {t["text"]: t["id"] for t in page["text"]}
    by_x = lambda x0, x1: [x["id"] for x in page["drawings"] if x0 <= x["bbox"][0] and x["bbox"][2] <= x1]  # noqa: E731
    texts_in = lambda x0, x1: [t["id"] for t in page["text"] if x0 <= t["bbox"][0] and t["bbox"][2] <= x1  # noqa: E731
                               and t["bbox"][1] > 80]
    blocks = [{"type": "heading", "level": 1, "ids": [ids["Category outlook"]]}]
    for k, name in enumerate(NAMES):
        x0, x1 = 15 + k * 145, 15 + k * 145 + 140
        own = [i for i in texts_in(x0, x1) if i != ids[name]]
        points = []
        for j, h in enumerate((30, 50, 70)):
            v = next(t for t in page["text"] if t["text"] == str(h + k) and x0 <= t["bbox"][0] <= x1)
            points.append({"label": ("2020", "2025", "2030")[j], "series": "", "value": str(h + k), "value_id": v["id"]})
        b = {"type": "chart", "chart_kind": "bar_vertical", "title_ids": [ids[name]], "unit": "", "series": [],
             "values_printed": True, "points": points, "note_ids": [], "ids": by_x(x0, x1) + own}
        if k in untitled:
            b["title_ids"], b["ids"] = [], b["ids"] + [ids[name]]
        if k == 0:
            # (the label gave the group's title, and the unit over the group, to the first chart)
            b["title_ids"] = [ids["Market size potential by illustrative category"], ids[name]]
            b["ids"] = b["ids"] + [ids["(Rs cr.)"]]
        blocks.append(b)
    labels = [{"page": 1, "page_title": "Category outlook", "title_ids": [ids["Category outlook"]],
               "page_role": "content", "blocks": blocks}]
    doc = assemble(shown, labels, bd.metadata(META, "0" * 64, 1))
    lp = [{**labels[0], "width": 600, "height": 300, "pieces": {k: page[k] for k in ("text", "images", "drawings")}}]
    return data, doc, lp


def test_sibling_charts_under_one_title_are_one_group_headed_by_that_title():
    # jpm p6 and p11: the title printed over a set of charts was given to one of them; on the web page it
    # sat beside or over that one chart alone, its siblings set at other sizes in other rows
    data, doc, lp = _group_build()
    blocks = [b for s in doc["sections"] for b in s["blocks"] if b["type"] != "page_marker"]
    heads = [b for b in blocks if b.get("chart_group_head")]
    assert len(heads) == 1
    head = heads[0]
    assert head["type"] == "heading"
    assert _text(head, doc["figures"]) == "Market size potential by illustrative category (Rs cr.)"
    charts = [b for b in blocks if b["type"] == "chart"]
    assert [c.get("chart_group") for c in charts] == [head["chart_group_head"]] * 4
    k = blocks.index(head)
    assert blocks[k + 1:k + 5] == charts                       # (right after their heading, in the PDF's order)
    assert [_text(c["title"], doc["figures"]) for c in charts] == list(NAMES)     # (each keeps its own name)
    files = site_v2.render_report_v2(doc, theme=THEME, pdf_bytes=data, pieces=lp)
    html = files["fy2026/annual-report/index.html"].decode()
    main = html[html.index("<main"):html.index("</main>")]
    grp = re.search(r'<div class="v2-group" role="group" aria-labelledby="([^"]+)">(.*?)</div></div>', main, re.S)
    assert grp, main
    assert re.search(rf'<h\d class="v2-h" id="{grp.group(1)}">Market size potential by illustrative category \(Rs cr\.\)</h\d>',
                     grp.group(2))
    assert "--gc:4;" in grp.group(2)                           # (all four in one row: they fit)
    cells = re.findall(r'<div class="v2-group-cell">(.*?)(?=<div class="v2-group-cell">|$)', grp.group(2), re.S)
    assert len(cells) == 4
    for name, cell in zip(NAMES, cells):
        assert name in cell


def test_a_group_chart_with_no_title_of_its_own_is_named_by_its_group_and_its_words_read_apart():
    # jpm p6: the quarter charts Q1..Q4 have no title but the one over them all; their pictures were named
    # by the page's heading instead, and the words under a chart ("58 69 128 Q1") ran into one ("5869128Q1")
    data, doc, lp = _group_build(untitled=(1,))
    charts = [b for s in doc["sections"] for b in s["blocks"] if b["type"] == "chart"]
    beta = charts[1]
    assert beta.get("chart_group") and not (beta.get("title") or {}).get("ids")
    files = site_v2.render_report_v2(doc, theme=THEME, pdf_bytes=data, pieces=lp)
    html = files["fy2026/annual-report/index.html"].decode()
    fig = re.search(rf'<figure[^>]* id="{beta["id"]}".*?</figure>', html, re.S).group(0)
    assert re.search(r'<title id="[^"]+-cut-t">Market size potential by illustrative category \(Rs cr\.\)</title>', fig), fig[:600]
    words = re.search(r'<p class="v2c-texts">(.*?)</p>', fig, re.S)
    assert words and "Beta" in words.group(1) and words.group(1).count("<span>") >= 2
    assert "</span><span>" not in words.group(1)              # (each word its own, as a reader reads it)


def test_a_groups_rows_are_filled_evenly():
    # eight charts that fit four to a row: two rows of four, never five and three
    def plan(n, w):
        head = {"type": "heading", "id": "h", "chart_group_head": "g", "level": 2, "runs": []}
        cs = [{"type": "chart", "id": f"c{k}", "chart_group": "g", "cutout": {"w": w, "max": round(w * 1.6)}} for k in range(n)]
        s = {"plan": [{"b": head, "marker": None, "anchor": False, "title": [], "page": 1}]
             + [{"b": c, "marker": None, "anchor": False, "title": [], "page": 1} for c in cs]}
        site_v2._chart_groups(s)
        return s["plan"]
    p = plan(8, 180.0)
    assert len(p) == 1 and len(p[0]["group"]) == 8 and p[0]["group_cols"] == 4 and p[0]["group_cols_m"] == 2
    assert plan(5, 180.0)[0]["group_cols"] == 3
    assert plan(4, 180.0)[0]["group_cols"] == 4
    assert plan(3, 400.0)[0]["group_cols"] == 2                # (two fit: rows of two and one)
    one = plan(1, 180.0)
    assert [it["b"]["id"] for it in one] == ["h", "c0"] and not any(it.get("group") for it in one)


def test_charts_side_by_side_each_with_its_own_title_on_one_line_are_no_group():
    # two charts, each titled over itself on the same line: neither title is over both
    d = pymupdf.open()
    pg = d.new_page(width=600, height=300)
    pg.insert_text((20, 30), "Two charts", fontsize=16)
    for k, name in enumerate(("Revenue from operations in the year", "Profit before tax in the year")):
        x0 = 20 + k * 290
        pg.insert_text((x0, 70), name, fontsize=12)
        for j, h in enumerate((30, 50, 70)):
            x = x0 + 20 + j * 60
            sh = pg.new_shape()
            sh.draw_rect(pymupdf.Rect(x, 200 - h, x + 30, 200))
            sh.finish(color=None, fill=(0.3, 0.4, 0.7))
            sh.commit()
            pg.insert_text((x + 6, 197 - h), str(h + k), fontsize=8)
    data = d.tobytes()
    shown = _pieces(data)
    attach_words(data, shown)
    page = shown[0]
    ids = {t["text"]: t["id"] for t in page["text"]}
    blocks = [{"type": "heading", "level": 1, "ids": [ids["Two charts"]]}]
    for k, name in enumerate(("Revenue from operations in the year", "Profit before tax in the year")):
        x0, x1 = 15 + k * 290, 15 + k * 290 + 280
        vals = [t for t in page["text"] if t["text"].isdigit() and x0 <= t["bbox"][0] <= x1]
        blocks.append({"type": "chart", "chart_kind": "bar_vertical", "title_ids": [ids[name]], "series": [],
                       "points": [{"label": str(j), "series": "", "value": v["text"], "value_id": v["id"]} for j, v in enumerate(vals)],
                       "ids": [x["id"] for x in page["drawings"] if x0 <= x["bbox"][0] <= x1] + [v["id"] for v in vals]})
    labels = [{"page": 1, "page_title": "Two charts", "title_ids": [ids["Two charts"]], "page_role": "content", "blocks": blocks}]
    doc = assemble(shown, labels, bd.metadata(META, "0" * 64, 1))
    blocks = [b for s in doc["sections"] for b in s["blocks"]]
    assert not any(b.get("chart_group") or b.get("chart_group_head") for b in blocks)


# ------------------------------------------------------------------ the slides' template picture

def _ground_doc():
    """Three slides printed on one template picture (the full page, its header band and corner swoosh
    in it); on the first, a diagram of three boxes the label gave the template to, and a paragraph
    under it (jpm p3: the cut ran over the whole slide, the paragraph inside it)."""
    pages, pp = [], {}
    for n in (1, 2, 3):
        ground = P(f"p{n}-i1", "image", (0.0, 0.0, 960.0, 540.0), {"sha1": "t" * 40, "file": "images/x5.png"})
        title = P(f"p{n}-t1", "text", (20.0, 12.0, 400.0, 34.0), {"text": f"Slide {n}", "color": "#ffffff"})
        pp[n] = [ground, title]
        pages.append({"page": n, "width": 960.0, "height": 540.0, "header_footer_ids": [], "title_ids": [f"p{n}-t1"]})
    boxes = [P(f"p1-d{k}", "drawing", (80.0 + 280 * k, 150.0, 320.0 + 280 * k, 260.0), {"fill": "#dde6f4", "paths": 1})
             for k in range(3)]
    words = [P(f"p1-t{k + 2}", "text", (100.0 + 280 * k, 190.0, 300.0 + 280 * k, 210.0), {"text": f"Direction {k + 1}"})
             for k in range(3)]
    para = P("p1-t9", "text", (80.0, 420.0, 880.0, 440.0), {"text": "Enhance scale through partnerships"})
    pp[1] += boxes + words + [para]
    diagram = {"id": "s1b2", "type": "diagram", "ids": ["p1-i1"] + [p.id for p in boxes + words],
               "nodes": [{"ids": [w.id]} for w in words], "source": {"page": 1}}
    text = {"id": "s1b3", "type": "paragraph", "ids": ["p1-t9"], "source": {"page": 1}}
    doc = {"pages": pages, "sections": [{"id": "s1", "blocks": [diagram, text]}]}
    return doc, pp


def test_the_slides_template_picture_never_stretches_a_cut_over_the_slide():
    doc, pp = _ground_doc()
    units = site_v2.plan_units(doc, pp)
    assert "s1b2" in units
    own = {p.id for p in units["s1b2"]["own"]}
    assert "p1-i1" not in own
    clip = cutouts.area_of(units["s1b2"]["own"], (0.0, 0.0, 960.0, 540.0))
    assert clip[1] >= 140 and clip[3] <= 270          # (the boxes, not the header band nor the paragraph)
    assert "p1-i1" in {p.id for p in units["s1b2"]["others"]}      # (and the cut doesn't draw it)


def test_a_picture_group_leaves_out_the_slides_template_picture():
    # jpm p10: the product photos' group carried the template picture: its header band and swoosh shown
    doc, pp = _ground_doc()
    photo = P("p2-i2", "image", (100.0, 120.0, 400.0, 300.0), {"sha1": "p" * 40, "file": "images/x9.png"})
    pp[2].append(photo)
    group = {"id": "s2b1", "type": "image", "image_kind": "product_photo", "ids": ["p2-i1", "p2-i2"],
             "images": [{"id": "p2-i1", "file": "images/x5.png"}, {"id": "p2-i2", "file": "images/x9.png"}],
             "source": {"page": 2}}
    doc["sections"].append({"id": "s2", "blocks": [group]})
    site_v2.drop_grounds(doc, pp)
    assert [im["id"] for im in group["images"]] == ["p2-i2"]


# ------------------------------------------------------------------ a cut diagram's words as text

def _diagram_pdf() -> bytes:
    """Three boxes in a row joined by arrows, each with its name in bold and a line saying more under it
    (jpm p3 / p15: a framework shown as printed, its words in the picture only)."""
    d = pymupdf.open()
    pg = d.new_page(width=600, height=300)
    pg.insert_text((20, 30), "Our approach", fontsize=16)
    for k, (name, more) in enumerate((("Sourcing", "Farm links in 12 states"), ("Making", "Plants near markets"),
                                      ("Selling", "Reach of 2 million outlets"))):
        x0 = 20 + k * 195
        sh = pg.new_shape()
        sh.draw_rect(pymupdf.Rect(x0, 80, x0 + 170, 170))
        sh.finish(color=(0.2, 0.3, 0.6), fill=(0.86, 0.9, 0.97), width=1.5)
        sh.commit()
        pg.insert_text((x0 + 10, 110), name, fontsize=12, fontname="hebo")
        pg.insert_text((x0 + 10, 140), more, fontsize=9, fontname="helv")
        if k < 2:
            sh = pg.new_shape()
            sh.draw_polyline([(x0 + 172, 125), (x0 + 190, 125)])
            sh.finish(color=(0.2, 0.3, 0.6), width=2, closePath=False)
            sh.commit()
    return d.tobytes()


def _diagram_build(parts=None):
    data = _diagram_pdf()
    shown = _pieces(data)
    attach_words(data, shown)
    page = shown[0]
    ids = {t["text"]: t["id"] for t in page["text"]}
    names = [("Sourcing", "Farm links in 12 states"), ("Making", "Plants near markets"), ("Selling", "Reach of 2 million outlets")]
    b = {"type": "diagram", "diagram_kind": "process_flow", "title_ids": [],
         "nodes": [[ids[a], ids[z]] for a, z in names], "edges": [{"from": 0, "to": 1}, {"from": 1, "to": 2}],
         "note_ids": [], "ids": [x["id"] for x in page["drawings"]]}
    if parts is not None:
        b["parts"] = parts(ids)
    labels = [{"page": 1, "page_title": "Our approach", "title_ids": [ids["Our approach"]], "page_role": "content",
               "blocks": [{"type": "heading", "level": 1, "ids": [ids["Our approach"]]}, b]}]
    doc = assemble(shown, labels, bd.metadata(META, "0" * 64, 1))
    lp = [{**labels[0], "width": 600, "height": 300, "pieces": {k: page[k] for k in ("text", "images", "drawings")}}]
    return data, doc, lp


def _parts_text(b: dict, figures: dict) -> list[tuple[str, list[str]]]:
    return [(_text({"runs": p["label"]}, figures), [_text({"runs": t}, figures) for t in p["text"]]) for p in b["parts"]]


def test_a_diagrams_nodes_give_its_parts_a_bold_name_naming_the_lines_under_it():
    data, doc, lp = _diagram_build()
    dg = next(b for s in doc["sections"] for b in s["blocks"] if b["type"] == "diagram")
    assert _parts_text(dg, doc["figures"]) == [("Sourcing", ["Farm links in 12 states"]), ("Making", ["Plants near markets"]),
                                               ("Selling", ["Reach of 2 million outlets"])]
    # (its numbers are the figures its nodes show: no new figure)
    nums = [r["f"] for p in dg["parts"] for t in p["text"] for r in t if "f" in r]
    node = [r["f"] for nd in dg["nodes"] for r in nd["runs"] if "f" in r]
    assert nums and sorted(nums) == sorted(node)
    files = site_v2.render_report_v2(doc, theme=THEME, pdf_bytes=data, pieces=lp)
    html = files["fy2026/annual-report/index.html"].decode()
    main = html[html.index("<main"):html.index("</main>")]
    fig = re.search(r'<figure class="v2-unit v2-unit-diagram".*?</figure>', main, re.S)
    assert fig, main                                       # (shown as printed: a cut)
    box = re.search(r'<details class="v2-data"><summary>Diagram text</summary>(.*?)</details>', fig.group(0), re.S)
    assert box
    items = re.findall(r'<li><span class="v2-part-l">(.*?)</span> <span class="v2-part-t">(.*?)</span></li>', box.group(1), re.S)
    plain = [(re.sub(r"<[^>]+>", "", a), re.sub(r"<[^>]+>", "", z)) for a, z in items]
    assert plain == [("Sourcing", "Farm links in 12 states"), ("Making", "Plants near markets"),
                     ("Selling", "Reach of 2 million outlets")]


def test_the_readings_parts_order_and_name_a_diagrams_words():
    # the reading says the last box names the first's line (a callout joined by a line): its parts as read
    def parts(ids):
        return [{"label_ids": [ids["Selling"]], "items": [{"ids": [ids["Reach of 2 million outlets"]]}]},
                {"label_ids": [ids["Sourcing"], ids["Making"]], "items": [{"ids": [ids["Farm links in 12 states"]]},
                                                                          {"ids": [ids["Plants near markets"]]}]}]
    _, doc, _ = _diagram_build(parts)
    dg = next(b for s in doc["sections"] for b in s["blocks"] if b["type"] == "diagram")
    assert _parts_text(dg, doc["figures"]) == [("Selling", ["Reach of 2 million outlets"]),
                                               ("Sourcing Making", ["Farm links in 12 states", "Plants near markets"])]


def test_the_parts_reading_keeps_a_diagrams_own_lines_each_once():
    from app.v2 import label as lb
    page = {"page": 3, "width": 600, "height": 300, "text": [
        {"id": f"p3-t{k}", "bbox": [10.0 * k, 10, 10.0 * k + 8, 20], "text": f"line {k}"} for k in range(1, 7)]}
    lp = {"blocks": [{"type": "heading", "ids": ["p3-t1"]},
                     {"type": "diagram", "title_ids": ["p3-t2"], "nodes": [["p3-t3", "p3-t4"], ["p3-t5"]], "ids": ["p3-t6"]}]}
    text, diags = lb.parts_job(page, lp)
    assert diags == {1: ["p3-t3", "p3-t4", "p3-t5", "p3-t6"]}        # (its title is no part)
    assert "p3-t1 " not in text and "p3-t2 " not in text and "DIAGRAM 1" in text
    answer = {"diagrams": [{"diagram": 1, "parts": [
        {"label_ids": ["p3-t3", "p3-t3", "p3-t1"], "items": [{"ids": ["p3-t4", "p3-t3", "p3-t4"]}]},          # (a foreign line, a line twice)
        {"label_ids": ["p3-t6"], "items": []}]}]}
    assert lb.apply_parts(lp, answer, diags) == 1
    assert lp["blocks"][1]["parts"] == [{"label_ids": ["p3-t3"], "items": [{"ids": ["p3-t4"]}]},
                                        {"label_ids": [], "items": [{"ids": ["p3-t5"]}]},    # (left out: in its place)
                                        {"label_ids": ["p3-t6"], "items": []}]
    lp2 = {"blocks": [{}, {"type": "diagram", "nodes": [["p3-t3", "p3-t4"], ["p3-t5"]], "ids": ["p3-t6"]}]}
    thin = {"diagrams": [{"diagram": 1, "parts": [{"label_ids": ["p3-t3"], "items": []}]}]}
    assert lb.apply_parts(lp2, thin, {1: ["p3-t3", "p3-t4", "p3-t5", "p3-t6"]}) == 0 and "parts" not in lp2["blocks"][1]


def test_a_charts_values_table_keeps_every_value_read_without_a_series_name():
    # jpm p6 Q4: bars 93 175 228 256 and the line's 3.2% .. 8.1% read with no series names; each bar
    # value was overwritten by its year's margin, so the bars' values were nowhere in the page's text
    from app.render import charts_svg
    q4 = {"type": "chart", "chart_kind": "combo_bar_line", "series": [],
          "categories": [{"name": "FY17", "runs": [{"t": "FY17"}]}, {"name": "FY18", "runs": [{"t": "FY18"}]}],
          "points": [{"category": 0, "series": None, "value": "93"}, {"category": 1, "series": None, "value": "175"},
                     {"category": 0, "series": None, "value": "3.2%"}, {"category": 1, "series": None, "value": "5.7%"}]}
    vt = charts_svg.values_table(q4, {})
    assert vt["multi"] and [[c["runs"][0]["t"] for c in r["cells"]] for r in vt["rows"]] == [["93", "3.2%"], ["175", "5.7%"]]
    # a line read with no category names: each value its own row, in order, none lost
    line = {"type": "chart", "chart_kind": "line", "series": [], "categories": [],
            "points": [{"label": "", "value": v} for v in ("115", "59", "71")]}
    vt = charts_svg.values_table(line, {})
    assert [[c["runs"][0]["t"] for c in r["cells"]] for r in vt["rows"]] == [["115"], ["59"], ["71"]]
    # (a chart naming its series keeps its points where they say)
    named = {"type": "chart", "chart_kind": "bar_vertical", "series": ["A", "B"],
             "categories": [{"name": "FY17", "runs": [{"t": "FY17"}]}],
             "points": [{"category": 0, "series": "A", "value": "1"}, {"category": 0, "series": "B", "value": "2"}]}
    vt = charts_svg.values_table(named, {})
    assert [[c["runs"][0]["t"] for c in r["cells"]] for r in vt["rows"]] == [["1", "2"]]


# ------------------------------------------------------------------ a line's markers are no direction marks

class _W:
    def __init__(self, bbox, text):
        self.bbox, self.text, self.style = tuple(bbox), text, (False, False, 0)


def _markers_page(shapes):
    """Numbers over small black shapes (a line chart's labels over its markers): `shapes` "box" or "down"."""
    d = pymupdf.open()
    pg = d.new_page(width=400, height=200)
    words, drawings = [], []
    for k, shape in enumerate(shapes):
        x = 40 + 60 * k
        pg.insert_text((x, 100), f"{k + 2}.5%", fontsize=10)
        words.append(_W((x, 92.0, x + 24, 101.0), f"{k + 2}.5%"))
        box = (x + 8, 104.0, x + 15, 111.0)
        sh = pg.new_shape()
        if shape == "down":
            sh.draw_polyline([(box[0], box[1]), (box[2], box[1]), ((box[0] + box[2]) / 2, box[3]), (box[0], box[1])])
        else:
            sh.draw_rect(pymupdf.Rect(box))
        sh.finish(color=None, fill=(0, 0, 0), closePath=True)
        sh.commit()
        drawings.append({"id": f"p1-d{k + 1}", "bbox": list(box), "fill": "#000000", "paths": 1})
    return d, {"page": 1, "drawings": drawings}, words


def test_a_shape_among_a_lines_markers_is_no_direction_mark():
    # jpm p6: the EBITDA margin line's square markers, a line drawn through some of them, read as ▼ by
    # their numbers: "4.5%" became a fall (-4.5) in the chart's values
    from app.v2 import marks
    d, pg, words = _markers_page(["box", "down", "box", "box"])
    assert marks.find(d[0], pg, words) == []
    d, pg, words = _markers_page(["down", "down", "down"])            # (a column of real falls: each one a mark)
    assert [m["points"] for m in marks.find(d[0], pg, words)] == ["down"] * 3
    d, pg, words = _markers_page(["down"])
    assert [m["points"] for m in marks.find(d[0], pg, words)] == ["down"]


def test_combo_amounts_aligned_to_each_category_join_the_percentages_in_the_values_table():
    from app.render import charts_svg

    def read(shift_middle):
        pdf = pymupdf.open()
        page = pdf.new_page(width=370, height=240)
        page.insert_text((15, 26), "Quarterly sales", fontsize=16)
        labels = ("FY17", "FY18", "FY19")
        rates = ("2.4%", "3.4%", "4.4%")
        amounts = ("58", "72", "93")
        for i, center in enumerate((65, 175, 285)):
            shape = page.new_shape()
            shape.draw_rect(pymupdf.Rect(center - 20, 124 - 12 * i, center + 20, 184))
            shape.finish(color=None, fill=(0.1, 0.3, 0.6))
            shape.commit()
            for text, y in ((labels[i], 206), (rates[i], 104 - i * 8), (amounts[i], 172)):
                x = center - pymupdf.get_text_length(text, fontsize=10) / 2
                if shift_middle and i == 1 and text == amounts[i]:
                    x += 35
                page.insert_text((x, y), text, fontsize=10)
        data = pdf.tobytes()
        pdf.close()
        pieces = _pieces(data)
        attach_words(data, pieces)
        ids = {line["text"]: line["id"] for line in pieces[0]["text"]}
        chart = {"type": "chart", "chart_kind": "combo_bar_line", "series": [], "points": [
            {"label": lab, "series": "", "value": rate, "value_id": ids[rate]} for lab, rate in zip(labels, rates)],
            "ids": [ids[t] for t in (*labels, *amounts)] + [d["id"] for d in pieces[0]["drawings"]]}
        heading = {"type": "heading", "level": 1, "ids": [ids["Quarterly sales"]]}
        doc = assemble(pieces, [{"page": 1, "blocks": [heading, chart]}], META)
        block = next(b for s in doc["sections"] for b in s["blocks"] if b["type"] == "chart")
        rows = charts_svg.values_table(block, doc["figures"])["rows"]
        values = [[doc["figures"][cell["runs"][0]["f"]]["raw"] for cell in row["cells"]] for row in rows]
        return values, [_text(t, doc["figures"]) for t in block.get("texts", [])]

    assert read(False) == ([["58", "2.4%"], ["72", "3.4%"], ["93", "4.4%"]], [])
    values, loose = read(True)
    assert values == [["2.4%"], ["3.4%"], ["4.4%"]]
    assert sorted(loose) == ["58", "72", "93"]


def test_group_members_use_their_printed_axis_caption_and_table_units_for_readers():
    from app.render import site

    figures = {}
    for fid, raw, box in [("c1", "FY17", [10, 130, 34, 140]), ("c2", "FY18", [90, 130, 114, 140]),
                          ("q", "Q4", [56, 145, 68, 155])]:
        figures[fid] = {"id": fid, "raw": raw, "role": "chart_axis", "kind": "identifier",
                        "source": {"page": 1, "bbox": box}}
    chart = {"type": "chart", "id": "quarter", "chart_kind": "combo_bar_line", "chart_group": "g",
             "categories": [{"runs": [{"f": c}]} for c in ("c1", "c2")],
             "texts": [{"runs": [{"f": "q"}]}],
             "points": [{"category": ci, "value": v} for ci, vs in enumerate((("93", "3.2%"), ("175", "5.7%")))
                        for v in vs]}
    chart = site_v2._chart(chart, figures)
    assert chart["axis_caption"] == "Q4"
    render = site._ENV.get_template("_document.html").module.v2_chart
    page = str(render(chart, figures))
    assert 'aria-label="Q4"' in page
    assert '<summary aria-label="Chart values for Q4">Chart values</summary>' in page
    assert 'aria-labelledby="quarter-svg-t quarter-axis quarter-svg-d"' in page
    assert 'aria-labelledby="quarter-axis quarter-vcap"' in page and 'id="quarter-axis"' in page
    assert page.count('<th scope="col"><span class="sr-only">Value</span></th>') == 2
    # An offset callout outside the horizontal center does not identify the chart.
    figures["q"]["source"]["bbox"] = [10, 145, 22, 155]
    assert site_v2._chart_axis_caption(chart, figures) == ""


def test_unnamed_chart_columns_get_no_invented_reader_labels():
    from app import validation
    from app.render import charts_svg, site

    figures = {fid: {"id": fid, "raw": value, "kind": "number", "value": value, "status": "active",
                     "source": {"page": 1, "bbox": [0, 0, 10, 10]}}
               for fid, value in [("a", "73"), ("b", "101")]}
    chart = {"id": "brent", "type": "chart", "chart_kind": "line",
             "categories": [{"runs": [{"t": "July"}]}],
             "points": [{"category": 0, "figure": fid} for fid in figures]}
    rendered = str(site._ENV.get_template("_document.html").module.v2_chart(site_v2._chart(chart, figures), figures))
    assert rendered.count('<span class="sr-only">Value</span>') == 2 and "column A" not in rendered
    schema = {"figures": figures, "metadata": {}}
    assert not validation.check_rendered_html(schema, rendered, "chapter")
    wrong = rendered.replace(">101<", ">909<")
    issues = validation.check_rendered_html(schema, wrong, "chapter")
    assert any(i.severity == "blocking" and i.actual == "909" for i in issues)
    wide = {**chart, "points": [{"category": 0, "series": i, "figure": "a"} for i in range(28)]}
    assert set(charts_svg.values_table(wide, figures)["reader_headers"]) == {"Value"}


def test_diagram_keeps_its_printed_brand_when_grouped_with_the_running_logo():
    def plan(brand_box, other_box=None, brand_alt=None):
        doc, pp = _ground_doc()
        for n in (1, 2, 3):
            pieces = [P(f"p{n}-i2", "image", (890, 12, 950, 48), {"file": "images/header.png"})]
            if n == 1:
                pieces.append(P("p1-i3", "image", brand_box, {"file": "images/brand.png"}))
                if other_box:
                    pieces.append(P("p1-i4", "image", other_box, {"file": "images/other.png"}))
            pp[n].extend(pieces)
            logos = {"id": f"s{n}-logos", "type": "image", "image_kind": "logo", "source": {"page": n},
                     "ids": [p.id for p in pieces],
                     "images": [{"id": p.id, "file": p.data["file"], "bbox": p.bbox} for p in pieces]}
            logos["alt"] = "Brand of the running header"
            if n == 1 and brand_alt:
                logos["images"][1]["alt"] = brand_alt
            doc["sections"].append({"id": f"logo-section-{n}", "blocks": [logos]})
            if n == 1:
                brands = logos
        unit = site_v2.plan_units(doc, pp)["s1b2"]
        return brands.get("taken_into"), {p.id for p in unit["own"]}, unit.get("alts", {})

    inside = (110, 155, 150, 180)
    adjacent = (110, 275, 150, 300)
    owner, pieces, alts = plan(inside)
    assert owner == "s1b2" and "p1-i3" in pieces and "p1-i2" not in pieces
    assert "p1-i3" not in alts
    assert plan(inside, brand_alt="Printed brand")[2]["p1-i3"] == "Printed brand"
    owner, pieces, _ = plan(adjacent)
    assert owner is None and "p1-i3" not in pieces
    owner, pieces, _ = plan(inside, adjacent)
    assert owner is None and pieces.isdisjoint({"p1-i3", "p1-i4"})


def _framework_pieces():
    def band(id_, box):
        return P(id_, "drawing", box, {"fill": "#3e8832"})

    def text(id_, box, words, *, turned=False):
        return P(id_, "text", box, {"text": words, "turned": turned, "dir": [0, -1] if turned else [1, 0]})

    return [
        band("row1", (0, 20, 12, 92)), band("row2", (0, 92, 12, 166)),
        band("col1", (12, 0, 98, 20)), band("col2", (98, 0, 198, 20)),
        text("short", (1, 32, 11, 80), "Short term", turned=True),
        text("long", (1, 108, 11, 156), "Long term", turned=True),
        text("people", (21, 5, 66, 14), "People"),
        text("public", (110, 2, 160, 10), "Public"),
        text("health", (108, 10, 162, 18), "Health"),
        text("school", (21, 56, 65, 65), "School"),
        text("rural", (114, 55, 166, 65), "Rural clinics"),
        text("visits", (114, 63, 166, 73), "10 visits"),
        text("jobs", (21, 120, 66, 130), "Training"),
        text("care", (115, 120, 167, 130), "Nutrition"),
    ]


def test_framework_disclosure_and_markdown_preserve_both_printed_axes_and_figure_values():
    from app.render import site

    figures = {"v10": {"raw": "10", "source": {"page": 1, "bbox": (114, 63, 126, 72)}}}
    matrix = site_v2._framework_matrix(_framework_pieces(), figures, 1)
    assert matrix and matrix["rows"][0]["cells"][1][0][-2] == {"f": "v10"}
    b = {"id": "framework", "type": "diagram", "title": [], "matrix": matrix,
         "nodes": [], "parts": [{"label": [{"t": "Old partial reading"}], "text": []}]}
    html = str(site._ENV.get_template("_document.html").module.v2_parts(b, figures))
    md = "\n".join(site_v2._md_block(b, figures, "/"))
    assert '<th scope="col">Public Health</th>' in html
    assert '<th scope="row">Short term</th>' in html and '<th scope="row">Long term</th>' in html
    assert "Old partial reading" not in html
    assert re.sub(r"<[^>]+>", "", html).count("Rural clinics 10 visits") == 1
    assert "| Short term | School | Rural clinics 10 visits |" in md
    assert "| Long term | Training | Nutrition |" in md


def test_framework_requires_source_bands_and_an_unambiguous_place_for_every_printed_caption():
    pieces = _framework_pieces()
    assert site_v2._framework_matrix(pieces, {}, 1) is None  # no figure for the printed count
    figures = {"v10": {"raw": "10", "source": {"page": 1, "bbox": (114, 63, 126, 72)}}}
    assert site_v2._framework_matrix([p for p in pieces if p.id != "row2"], figures, 1) is None
    stray = P("neighbour", "text", (205, 50, 230, 60), {"text": "Neighbour's heading"})
    assert site_v2._framework_matrix(pieces + [stray], figures, 1) is None
    split_cell = P("crossing", "text", (85, 120, 119, 130), {"text": "Spans both columns"})
    assert site_v2._framework_matrix(pieces + [split_cell], figures, 1) is None
