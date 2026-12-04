"""A chart's values are paired with names only where the page's geometry proves it, and the cover's
key figures carry only the words that name them on their own page.

  - a value is named by a category only when it stands straight over one name of a row of short
    names (no number among them), nothing set between, and the row names two or more values and
    at least half of its names (layout.category_pairs); otherwise the value has no name and is
    no row of a "Chart values" table (its words stay the chart's, in reading order);
  - a number set beside a name on its line (a step's or a list item's number), numbers among the
    names of a table's rows, words scattered under the values: no pairing;
  - the web page lists a picture's words the same way: pairs only where proven, every other word
    (numbers too) as it reads;
  - a key figure is one number (no year, no step's count) with a label set right by it that names
    it (no other number in it, not a sentence's fragment); the strip's page title is the heading
    on the figure's own page, never one carried over from an earlier page.
"""

from __future__ import annotations

import re

from app.extraction import layout
from app.extraction.pdf import PageData, Word
from app.extraction.schema_builder import Builder
from app.render import ai_layout, site
from app.render.elements import Element

W, H = 960.0, 540.0
META = {"company_name": "Acme Ltd", "report_type": "investor_presentation", "fiscal_year": 2026,
        "period": "q2", "currency": "INR", "reporting_unit": "₹ crore", "reporting_unit_canonical": "crore"}


def line(text, x, y, size=10.0) -> list[Word]:
    out, cx = [], x
    for t in text.split():
        w = Word(t, (cx, y, cx + 0.55 * size * len(t), y + size), 1.0, size, False)
        out.append(w)
        cx = w.bbox[2] + 0.3 * size
    return out


def centred(text, xc, y, size=10.0) -> list[Word]:
    width = 0.55 * size * len(text.replace(" ", "")) + 0.3 * size * text.count(" ")
    return line(text, xc - width / 2, y, size)


def block(words, region, drawn=False):
    # (`drawn`: a region of coloured shapes, as pdf._chart_regions finds them; else a picture)
    p = PageData(1, W, H, "text_layer", words, "test", **({"chart_regions": [region]} if drawn else {"image_regions": [region]}))
    (el,) = [e for e in layout.analyse_page(p, set(), 10.0) if isinstance(e, layout.ChartEl)]
    b = Builder(META, [p])
    blk = b.chart_block(el, 1, "s1", "b1")
    text = lambda runs: "".join(b.figures[r["f"]]["raw"] if "f" in r else r["t"] for r in runs)  # noqa: E731
    return blk, text


def test_values_standing_over_a_row_of_categories_are_paired():
    ws = []
    for xc, v, h, year in ((60, "120", 80, "FY22"), (130, "135", 60, "FY23"), (200, "150", 40, "FY24")):
        ws += centred(v, xc, h) + centred(year, xc, 160)
    blk, text = block(ws, (30, 30, 240, 180))
    assert [(p["label_text"], text(p["value"])) for p in blk["points"]] == [("FY22", "120"), ("FY23", "135"), ("FY24", "150")]


def test_numbers_beside_names_are_steps_and_name_no_category():
    # numbered steps: each number on the line of its step's name, the step's words under it
    ws = []
    for k, (x, name) in enumerate(((40, "Identify topics"), (200, "Engage stakeholders"), (360, "Validate results"))):
        ws += line(str(k + 1), x, 60, 14) + line(name, x + 16, 62) + line("Short note", x + 16, 120)
    blk, text = block(ws, (20, 40, 520, 200), drawn=True)
    assert blk["points"] == []
    # every word and number stays the chart's own, in reading order
    said = " ".join(text(t) for t in blk.get("texts") or [])
    assert all(t in said for t in ("1", "2", "3", "Identify topics", "Validate results"))


def test_words_scattered_under_values_name_nothing():
    # values over a passage: the lines under them are sentences, not a row of short names
    ws = centred("17", 60, 60) + centred("13", 200, 60) + centred("21", 340, 60)
    ws += line("Rights Loss Diversity Health", 30, 100) + line("Policy Financial Social", 150, 116)
    blk, _text = block(ws, (20, 40, 520, 140), drawn=True)
    assert blk["points"] == []


def test_numbers_among_names_make_a_tables_rows_not_an_axis():
    ws = line("Director", 40, 60) + line("3", 140, 60) + line("Chairman", 200, 60) + line("2", 300, 60)
    ws += line("Puri", 40, 80) + line("10", 140, 80) + line("Dutta", 200, 80) + line("7", 300, 80)
    blk, _text = block(ws, (20, 40, 400, 120))
    assert blk["points"] == []


def test_one_value_over_one_name_proves_nothing():
    ws = centred("120", 60, 60) + centred("FY22", 60, 120) + centred("Others", 300, 120) + centred("Total", 420, 120)
    blk, _text = block(ws, (20, 40, 480, 150))
    assert blk["points"] == []


def test_category_pairs_takes_a_two_line_name_and_leaves_a_far_row_alone():
    ws = centred("Q2", 60, 120) + centred("FY25", 60, 131) + centred("Q2", 140, 120) + centred("FY26", 140, 131)
    units = layout.label_units(ws)
    assert sorted(" ".join(w.text for w in u) for u in units) == ["Q2 FY25", "Q2 FY26"]
    boxes = [((min(w.bbox[0] for w in u), min(w.bbox[1] for w in u), max(w.bbox[2] for w in u), max(w.bbox[3] for w in u)),
              10.0, True, False) for u in units]
    values = [(52, 60, 68, 70), (132, 80, 148, 90), (400, 60, 416, 70)]     # the third over nothing
    assert set(layout.category_pairs(values, boxes)) == {0, 1}


def test_a_tile_grids_values_are_never_paired_with_the_next_tiles_titles():
    # two rows of tiles, each title set over its value: the second row's titles sit under the
    # first row's values, but each value has its own title right over it, nearer: no pairing
    # (Morgan p27 read "Specific Water Consumption 30%", the value of the tile above it)
    def unit(x0, y0, x1, y1):
        return ((x0, y0, x1, y1), 16.0, True, False)
    titles = [unit(55, 107, 133, 142), unit(190, 107, 293, 142), unit(344, 107, 432, 142),
              unit(108, 299, 208, 334), unit(268, 298, 369, 333), unit(394, 299, 540, 334)]
    values = [(188, 187, 230, 211), (336, 187, 378, 211), (107, 379, 149, 403)]
    assert layout.category_pairs(values, titles) == {}
    # a chart's values with a row of names right under them and none over them stay paired
    assert set(layout.category_pairs(values[:2], titles[3:])) == {0, 1}


# ------------------------------------------------------------------ the web page's picture words

def _label(id_, box, text, size=10.0):
    return Element(id_, "text", box, text=text, html=text, size=size, safe=True, lines=1)


def test_a_pictures_numbers_with_no_proven_category_are_listed_as_they_read():
    labels = [_label("l1", (40, 60, 60, 70), "11.4"), _label("l2", (100, 80, 120, 90), "7.7"),
              _label("l3", (30, 150, 140, 160), "Rights Loss Diversity Health"),
              _label("l4", (30, 20, 140, 32), "CPI WPI")]
    pic = Element("p1", "picture", (20, 10, 200, 170), meta={"labels": labels})
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic],
                            crop_url=lambda e: f"crop/{e.id}", W=W, H=H)
    assert "<dl" not in html and "<dt>" not in html
    assert '<p class="ai-pic-words">11.4</p>' in html and '<p class="ai-pic-words">7.7</p>' in html


# ------------------------------------------------------------------ the cover's key figures

FIGS = {"a": {"kind": "number", "raw": "10", "value": 10}, "b": {"kind": "number", "raw": "6", "value": 6},
        "c": {"kind": "number", "raw": "40", "value": 40}, "d": {"kind": "number", "raw": "1.2", "value": 1.2},
        "e": {"kind": "number", "raw": "2.5", "value": 2.5}, "g": {"kind": "number", "raw": "3.0", "value": 3.0},
        "h": {"kind": "number", "raw": "2030", "value": 2030},
        "s1": {"kind": "number", "raw": "1", "value": 1}, "s2": {"kind": "number", "raw": "2", "value": 2},
        "s3": {"kind": "number", "raw": "3", "value": 3}, "k": {"kind": "number", "raw": "4452", "value": 4452}}


def fig(fid: str) -> str:
    return f'<data value="{FIGS[fid]["value"]}" data-fig="{fid}">{FIGS[fid]["raw"]}</data>'


def text(i, box, words, size, html_=None):
    return Element(i, "text", box, text=words, html=html_ if html_ is not None else words, size=size, safe=True)


def picked(els):
    return [(re.sub(r"<[^>]+>", "", k["value"]), re.sub(r"<[^>]+>", "", k["label"]))
            for k in site._page_key_figures(els, FIGS, 12.0, [], 3)]


def test_a_key_figure_needs_words_that_name_it():
    els = [text("t1", (20, 100, 220, 140), "10 million", 36, fig("a") + " million"),
           text("t2", (20, 142, 220, 156), "From 6 million", 12, "From " + fig("b") + " million"),
           text("t3", (400, 100, 600, 140), "40 million kl", 36, fig("c") + " million kl"),
           text("t4", (400, 142, 700, 156), "over 1.2 million acres of land, equivalent to", 12,
                "over " + fig("d") + " million acres of land, equivalent to")]
    assert picked(els) == []
    # ...and with a name under it, it is one
    els[1] = text("t2", (20, 142, 220, 156), "Farmers reached", 12)
    assert picked(els) == [("10 million", "Farmers reached")]


def test_two_numbers_a_year_or_a_steps_count_is_no_key_figure():
    els = [text("t1", (20, 100, 220, 140), "2.5 3.0", 36, fig("e") + " " + fig("g")),
           text("t2", (20, 142, 220, 156), "Area Covered", 12),
           text("t3", (400, 100, 600, 140), "2030", 36, fig("h")),
           text("t4", (400, 142, 600, 156), "Transition", 12)]
    assert picked(els) == []
    steps = []
    for k, fid in enumerate(("s1", "s2", "s3")):
        x = 20 + 250 * k
        steps += [text(f"n{k}", (x, 100, x + 30, 140), FIGS[fid]["raw"], 36, fig(fid)),
                  text(f"m{k}", (x + 34, 110, x + 200, 126), f"Step name {'abc'[k]}", 12)]
    assert picked(steps) == []


def test_the_strips_page_title_is_the_figures_own_pages_heading_and_names_it():
    ranked = [{"page": 3, "ratio": 3.0, "order": 0, "value": fig("k"), "label": "Gross Revenue", "figs": ["k"]},
              {"page": 5, "ratio": 2.5, "order": 0, "value": fig("c"), "label": "Water Saved", "figs": ["c"]}]
    sections = [{"source": {"page": 2}, "heading": [{"t": "Business Review"}], "heading_text": "Business Review"},
                {"source": {"page": 5}, "heading": [{"t": "41.2% Pioneer in Green"}], "heading_text": "41.2% Pioneer in Green"}]
    got = site.linked_key_figures(ranked, {3: "#p3", 5: "#p5"}, sections)
    assert [(k["href"], k.get("page_runs")) for k in got] == [("#p3", None), ("#p5", None)]


def test_a_row_of_years_over_a_caption_set_across_the_chart_is_its_axis():
    # numeric category labels ("2009-10") along the bars' foot, a caption bar set across the
    # chart under them: the years are the axis and name the values over them
    ws = []
    for k, (v, h) in enumerate((("3642", 150), ("4482", 130), ("5545", 110), ("7012", 90))):
        xc = 80 + 70 * k
        ws += centred(v, xc, h) + centred(f"20{9 + k:02d}-{10 + k}", xc, 200)
    ws += line("3rd Largest FMCG Player in India", 90, 222)
    blk, text = block(ws, (40, 60, 400, 240), drawn=True)
    assert [(p["label_text"], text(p["value"])) for p in blk["points"]] == \
        [("2009-10", "3642"), ("2010-11", "4482"), ("2011-12", "5545"), ("2012-13", "7012")]


def test_axis_labels_the_pdf_stored_as_one_run_name_no_value():
    labels = [_label("l1", (40, 60, 60, 70), "5545"), _label("l2", (140, 50, 160, 60), "7012"),
              _label("l3", (20, 150, 180, 160), "2009-10 2010-11 2011-12 2012-13"),
              _label("l4", (200, 150, 360, 160), "2013-14 2014-15 2015-16 2016-17")]
    pic = Element("p1", "picture", (10, 10, 380, 170), meta={"labels": labels})
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic],
                            crop_url=lambda e: f"crop/{e.id}", W=W, H=H)
    assert "<dt>" not in html and '<p class="ai-pic-words">5545</p>' in html


def test_bars_drawn_as_one_path_across_the_slide_are_a_drawn_chart():
    # eleven bars filled in one go: the path's box covers more than a quarter of the slide, yet
    # each bar is a shape of its own, and the bars with their values are one chart
    import pymupdf

    from app.render.elements import _drawn_charts, _filled_paths
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    sh = p.new_shape()
    for k in range(11):
        x = 90 + 68 * k
        sh.draw_rect(pymupdf.Rect(x, 440 - 22 * (k + 1), x + 40, 440))
        p.insert_text((x + 6, 434 - 22 * (k + 1)), str(3000 + 900 * k), fontname="helv", fontsize=10)
        p.insert_text((x + 6, 456), f"FY{10 + k}", fontname="helv", fontsize=10)
    sh.finish(fill=(0, 0.13, 0.38), color=None)
    sh.commit()
    paths = _filled_paths(p)
    assert len(paths) == 11 and all(k == 1 for _f, _c, k in paths)
    tb = [b for b in p.get_text("rawdict")["blocks"] if b.get("type") == 0]
    (box,) = _drawn_charts((0, 0, W, H), paths, [], tb, W, H)
    assert box[0] <= 90 and box[2] >= 90 + 68 * 10 + 40 and box[3] >= 456
    # (a series path within a quarter of the slide stays one shape of its parts, as before)
    q = pymupdf.open().new_page(width=W, height=H)
    sh = q.new_shape()
    for k in range(5):
        sh.draw_rect(pymupdf.Rect(300 + 60 * k, 300, 340 + 60 * k, 400))
    sh.finish(fill=(0, 0.13, 0.38), color=None)
    sh.commit()
    assert [k for _f, _c, k in _filled_paths(q)] == [5]


def test_years_over_a_legend_are_dates_not_values():
    # the axis' year spans set over the legend's names: dates, never values of those names
    ws = centred("15-16", 80, 150) + centred("16-17", 200, 150)
    ws += centred("Value Added", 80, 180) + centred("Exchequer", 200, 180)
    ws += centred("120", 80, 60) + centred("135", 200, 80)
    blk, _text = block(ws, (40, 40, 260, 200), drawn=True)
    assert not [p for p in blk["points"] if p["label_text"] in ("Value Added", "Exchequer")]
    assert layout.names_a_period("2009-10") and layout.names_a_period("15-16") and not layout.names_a_period("12-14")
    assert layout.names_a_period("FY24") and not layout.names_a_period("2000")      # a bare 2000 may be an amount


def test_a_name_cut_short_or_a_unit_line_names_no_value():
    # values over the first line of longer names ("Paperboards &" / "Specialty Papers"), and over
    # their unit's line ("billion Gross Revenue"): neither is a whole category name
    # (the next lines set a little more than half a line under: not read as the same name)
    ws = centred("31%", 60, 60) + line("Paperboards &", 40, 80) + line("Specialty Papers", 40, 95.5)
    ws += centred("53%", 200, 60) + line("Branded &", 180, 80) + line("Packaged Foods", 180, 95.5)
    blk, _text = block(ws, (20, 40, 300, 110), drawn=True)
    assert blk["points"] == []
    ws = centred("808.67", 60, 60) + centred("billion Revenue", 60, 80) + centred("202.86", 220, 60) + centred("billion Profit", 220, 80)
    blk, _text = block(ws, (20, 40, 300, 110), drawn=True)
    assert blk["points"] == []


def test_a_contents_lines_page_span_is_no_key_figure():
    FIGS["r"] = {"kind": "number", "raw": "68-135", "value": 68}
    els = [text("t1", (20, 100, 420, 140), "Economic Value 68-135", 36, "Economic Value: " + fig("r"))]
    assert picked(els) == []


def test_a_kpi_tile_whose_value_is_a_span_is_no_key_figure():
    FIGS["r2"] = {"kind": "identifier", "raw": "68-135", "value": None}
    stat = {"label": [{"t": "Economic Value"}], "label_text": "Economic Value", "value": [{"f": "r2"}]}
    els = [text("t1", (20, 100, 220, 140), "68-135", 36, '<span data-fig="r2">68-135</span>')]
    assert site._page_key_figures(els, FIGS, 12.0, [stat], 2) == []


def test_values_on_the_trend_arrow_over_a_chart_picture_stay_on_the_chart():
    # a chart read from a picture, its trend arrow drawn over it as a filled shape, values set
    # on the arrow: they are the chart's words, never a label bar cut out above a trimmed picture
    import pymupdf

    from app.render.elements import page_elements
    doc = pymupdf.open()
    p = doc.new_page(width=W, height=H)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), 0)
    pix.set_rect(pix.irect, (200, 210, 240))
    p.insert_image(pymupdf.Rect(150, 90, 830, 420), pixmap=pix)
    p.draw_rect(pymupdf.Rect(190, 188, 760, 212), color=None, fill=(0.36, 0.6, 0.84))     # the arrow's band
    p.insert_text((490, 204), "10512 9731 9038 8122", fontname="helv", fontsize=11)
    for k, y in enumerate(("2008-09", "2009-10", "2010-11")):
        p.insert_text((200 + 200 * k, 410), y, fontname="helv", fontsize=9)
    schema = {"figures": {}, "sections": [{"blocks": [{"id": "b1", "type": "chart", "extracted": True, "from_image": True,
                                                       "points": [], "source": {"page": 1, "bbox": [150, 86, 835, 425]}}]}]}
    els = page_elements(p, schema, 1, [[150, 86, 835, 425]])
    assert not [e for e in els if e.kind == "text" and "10512" in e.text]
    (pic,) = [e for e in els if e.kind == "picture"]
    assert any("10512" in lb.text for lb in pic.meta.get("labels") or []) and pic.bbox[1] <= 100
