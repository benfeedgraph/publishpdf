"""Charts shown as the PDF prints them (app/render/cutouts.py, site_v2.plan_units / make_cuts): a
small PDF page made here with a vector bar chart (its title, bars, values and categories), a callout
set inside the chart, a paragraph whose first line runs into the chart's area, and a paragraph under
it. The chart is cut from its own page as an inline SVG holding only its own pieces (and the callout
it holds), its numbers kept as text, each the document's figure."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pymupdf
import pytest

from app import validation
from app.render import cutouts, site_v2
from app.render import theme as theming

THEME = theming.validate({})


def _page():
    d = pymupdf.open()
    pg = d.new_page(width=600, height=400)
    pg.draw_rect(pymupdf.Rect(0, 0, 600, 400), color=None, fill=(1, 1, 1))          # the page's white ground
    pg.insert_text((60, 50), "Revenue by quarter", fontsize=16)                       # the chart's title
    pg.draw_rect(pymupdf.Rect(80, 150, 140, 260), color=None, fill=(0.2, 0.3, 0.7))   # bar Q1
    pg.draw_rect(pymupdf.Rect(200, 110, 260, 260), color=None, fill=(0.2, 0.3, 0.7))  # bar Q2
    pg.insert_text((95, 145), "300", fontsize=11)
    pg.insert_text((215, 105), "345", fontsize=11)
    pg.insert_text((100, 280), "Q1", fontsize=11)
    pg.insert_text((220, 280), "Q2", fontsize=11)
    pg.insert_text((150, 80), "Record high", fontsize=11)                             # a callout inside the chart
    pg.insert_text((250, 200), "Costs rose sharply in the year", fontsize=11)        # another block's line, in the area
    pg.insert_text((250, 330), "as input prices went up.", fontsize=11)
    pg.insert_text((60, 370), "Revenue grew in the second quarter.", fontsize=11)    # the page's text under it
    return d


def _lines(page) -> list[dict]:
    out = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            text = "".join(sp["text"] for sp in ln["spans"]).strip()
            if text:
                out.append({"text": text, "bbox": [round(v, 2) for v in ln["bbox"]]})
    return out


@pytest.fixture(scope="module")
def built():
    d = _page()
    pdf = d.tobytes()
    lines = _lines(d[0])
    by_text = {}
    text_pieces = []
    for k, ln in enumerate(lines, 1):
        pid = f"p1-t{k}"
        by_text[ln["text"]] = pid
        text_pieces.append({"id": pid, "text": ln["text"], "bbox": ln["bbox"]})
    drawings = [{"id": "p1-d1", "bbox": [0, 0, 600, 400]}, {"id": "p1-d2", "bbox": [80, 150, 140, 260]},
                {"id": "p1-d3", "bbox": [200, 110, 260, 260]}]
    pieces = [{"page": 1, "pieces": {"text": text_pieces, "images": [], "drawings": drawings}}]
    box = {ln["text"]: ln["bbox"] for ln in lines}
    figures = {}

    def fig(raw, kind="number"):
        fid = f"p1f{len(figures) + 1}"
        figures[fid] = {"id": fid, "raw": raw, "kind": kind, "value": raw if kind == "number" else None,
                        "source": {"page": 1, "bbox": box[raw]}, "method": "text_layer", "confidence": 1.0,
                        "status": "active", "section_id": "s1"}
        return fid
    f300, f345, fq1, fq2 = fig("300"), fig("345"), fig("Q1", "period"), fig("Q2", "period")
    t = lambda s: by_text[s]  # noqa: E731
    doc = {
        "schema_version": "2.0",
        "metadata": {"company": "Sample Co", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
                     "period_label": "FY2026", "currency": "INR", "reporting_unit": "crore",
                     "source_pdf": {"sha256": "3" * 64, "page_count": 1}, "extraction": {}, "version": 1},
        "pages": [{"page": 1, "width": 600, "height": 400, "decoration_ids": ["p1-d1"]}],
        "figures": figures,
        "sections": [{"id": "s1", "heading": [{"t": "Results"}], "heading_text": "Results", "slug": "results", "pages": [1],
                      "blocks": [
                          {"id": "s1b1", "type": "page_marker", "page": 1, "ids": [], "source": {"page": 1, "bbox": [0, 0, 600, 400]}},
                          {"id": "s1b2", "type": "chart", "chart_kind": "bar_vertical",
                           "title": {"runs": [{"t": "Revenue by quarter"}], "ids": [t("Revenue by quarter")]},
                           "categories": [{"name": "Q1", "runs": [{"f": fq1}], "ids": [t("Q1")]},
                                          {"name": "Q2", "runs": [{"f": fq2}], "ids": [t("Q2")]}],
                           "series": [],
                           "points": [{"category": 0, "series": None, "value": "300", "figure": f300, "source": "text_layer"},
                                      {"category": 1, "series": None, "value": "345", "figure": f345, "source": "text_layer"}],
                           "ids": [t("Revenue by quarter"), t("300"), t("345"), t("Q1"), t("Q2"), "p1-d2", "p1-d3"],
                           "source": {"page": 1, "bbox": [60, 30, 270, 285]}},
                          {"id": "s1b3", "type": "paragraph", "role": "label", "runs": [{"t": "Record high"}],
                           "ids": [t("Record high")], "source": {"page": 1, "bbox": box["Record high"]}},
                          {"id": "s1b4", "type": "paragraph", "role": "paragraph",
                           "runs": [{"t": "Costs rose sharply in the year as input prices went up."}],
                           "ids": [t("Costs rose sharply in the year"), t("as input prices went up.")],
                           "source": {"page": 1, "bbox": [250, 190, 420, 335]}},
                          {"id": "s1b5", "type": "paragraph", "role": "paragraph",
                           "runs": [{"t": "Revenue grew in the second quarter."}],
                           "ids": [t("Revenue grew in the second quarter.")], "source": {"page": 1, "bbox": box["Revenue grew in the second quarter."]}}]}],
    }
    files = site_v2.render_report_v2(doc, theme=THEME, pdf_bytes=pdf, pieces=pieces)
    page = files["fy2026/annual-report/index.html"].decode()
    return doc, files, page


def _svg(page: str) -> str:
    fig = re.search(r'<figure class="v2-unit v2-unit-chart" id="s1b2".*?</figure>', page, re.S).group()
    return re.search(r'<svg\b.*</svg>', fig, re.S).group()


def test_the_chart_is_cut_from_its_page_as_an_inline_svg_with_its_own_words_as_text(built):
    doc, files, page = built
    svg = _svg(page)
    root = ET.fromstring(svg)
    assert root.get("role") == "img" and root.get("width") == "100%" and root.get("viewBox")
    words = " ".join(t for t in root.itertext())
    for w in ("Revenue by quarter", "300", "345", "Q1", "Q2", "Record high"):
        assert w in words, w
    # another block's words in the area are taken out of the cut; the page's other text isn't in it
    assert "Costs rose" not in words and "input prices" not in words and "second quarter" not in words
    assert "base64" not in svg


def test_every_number_in_the_cut_is_its_figure(built):
    doc, files, page = built
    root = ET.fromstring(_svg(page))
    marked = {}
    for e in root.iter():
        if e.get("data-fig"):
            marked[e.get("data-fig")] = "".join(e.itertext())
    for fid, raw in marked.items():
        assert doc["figures"][fid]["raw"] == raw
    assert set(marked.values()) == {"300", "345", "Q1", "Q2"}
    title = root.find("{http://www.w3.org/2000/svg}title").text
    assert title == "Revenue by quarter"


def test_a_callout_inside_the_chart_is_shown_in_it_and_nowhere_else(built):
    doc, files, page = built
    assert page.count("Record high") == 1 and "Record high" in _svg(page)
    # the paragraph only partly in the chart's area stays a paragraph of its own, whole
    assert "<p>Costs rose sharply in the year as input prices went up.</p>" in page
    assert "<p>Revenue grew in the second quarter.</p>" in page
    # the chart's title is in the cut, not again as text of the page (its only other copies: the
    # cut's <title> and <desc>, the values table folded under it, the structured data, the page's
    # meta description and image alt texts)
    shown = re.sub(r"<details\b.*?</details>|<script\b.*?</script>|<title\b.*?</title>|<desc\b.*?</desc>|<meta\b[^>]*>"
                   r"|\salt=\"[^\"]*\"", "", page, flags=re.S)
    assert shown.count("Revenue by quarter") == 1 and "Revenue by quarter" in _svg(shown)


def test_the_page_ground_is_left_out_and_the_values_table_is_folded_under_the_cut(built):
    doc, files, page = built
    svg = _svg(page)
    assert 'fill="#ffffff"' not in svg
    fig = re.search(r'<figure class="v2-unit v2-unit-chart" id="s1b2".*?</figure>', page, re.S).group()
    assert '<details class="v2-data">' in fig and re.search(r"<td><data value=\"300\" data-fig=\"p1f1\">300</data></td>", fig)


def test_the_cut_page_passes_the_sites_page_checks(built):
    doc, files, page = built
    issues = validation.check_bundle(doc, files)
    assert not issues, [(i.message, i.actual) for i in issues[:8]]


def test_a_picture_chart_is_the_pdfs_own_picture():
    own = [cutouts.Piece("p1-i1", "image", (10, 10, 210, 160), {"file": "images/x9.png"})]
    clip = cutouts.area_of(own, (0, 0, 600, 400))
    assert cutouts.picture_of(own, clip) is own[0]
    own.append(cutouts.Piece("p1-t1", "text", (12, 2, 80, 9), {"text": "Title"}))
    assert cutouts.picture_of(own, cutouts.area_of(own, (0, 0, 600, 400))) is None


def test_the_text_layer_marks_a_figure_of_several_words_whole_and_leaves_out_numbers_that_are_no_figure():
    p = cutouts.Piece("p1-t1", "text", (10, 10, 80, 22), {"text": "Q2 FY25 and 3.5", "size": 10})
    layer, missed = cutouts.text_layer([p], (0, 0, 100, 100), [("f1", "Q2 FY25", (10, 10, 45, 22)), ("f2", "3.5", (60, 10, 80, 22))])
    assert '<tspan data-fig="f1">Q2 FY25</tspan>' in layer and '<tspan data-fig="f2">3.5</tspan>' in layer and missed == 0
    assert 'fill-opacity="0"' in layer
    layer, missed = cutouts.text_layer([cutouts.Piece("p1-t2", "text", (10, 30, 80, 42), {"text": "page 12 of"})], (0, 0, 100, 100), [])
    assert "12" not in layer and missed == 1


# ------------------------------------------------------------------ what a cut shows and leaves out

P = cutouts.Piece


def test_a_loose_word_at_the_edge_is_held_whole_or_taken_out_whole():
    own = [P("p1-t1", "text", (100, 100, 200, 112), {"text": "Own words"})]
    clip = cutouts.area_of(own, (0, 0, 600, 400))
    mostly_in = P("p1-t2", "text", (150, 104, 210, 113), {"text": "Fiama"})       # mostly inside: the cut grows
    mostly_out = P("p1-t3", "text", (195, 92, 320, 104), {"text": "Elsewhere words"})  # mostly outside: taken out
    shown, gone, grown = cutouts.split(own + [mostly_in, mostly_out], own, clip, set())
    assert [p.id for p in gone] == ["p1-t3"]
    assert {p.id for p in shown} == {"p1-t1", "p1-t2"}
    assert cutouts._inside(mostly_in.bbox, grown, 0.0)


def test_a_frame_holding_only_removed_words_goes_with_them_and_a_backdrop_stays():
    own = [P("p1-t1", "text", (100, 100, 200, 112), {"text": "Own words"})]
    other = P("p1-t2", "text", (120, 140, 180, 150), {"text": "Other block"})
    other_frame = P("p1-d1", "drawing", (110, 135, 190, 155), {"fill": "#5a2d82"})   # the other block's panel
    backdrop = P("p1-d2", "drawing", (80, 90, 400, 170), {"fill": "#0b6e4f"})        # the unit's own panel, past the edge
    page = own + [other, other_frame, backdrop]
    clip = cutouts.area_of(own + [other_frame], (0, 0, 600, 400))
    shown, gone, _ = cutouts.split(page, own, clip, {"p1-t2"})
    assert {p.id for p in gone} == {"p1-t2", "p1-d1"}
    assert "p1-d2" in {p.id for p in shown}


def test_a_shell_is_not_worth_cutting():
    own = [P("p1-t1", "text", (100, 100, 160, 110), {"text": "Label"}), P("p1-d1", "drawing", (90, 90, 400, 300), {"fill": "#eeeeee"})]
    clip = cutouts.area_of(own, (0, 0, 600, 400))
    para = [P(f"p1-t{k}", "text", (120, 120 + 14 * k, 390, 132 + 14 * k), {"text": "words of another block"}) for k in range(2, 12)]
    assert not cutouts.worth_cutting(own, clip, para)
    assert cutouts.worth_cutting(own, clip, [P("p1-t20", "text", (300, 250, 330, 258), {"text": "note"})])
    assert not cutouts.worth_cutting([own[1]], clip, [])        # no word or picture of its own: nothing to show


def test_a_light_word_needs_its_backdrop_in_the_cut():
    white = P("p1-t1", "text", (100, 100, 160, 110), {"text": "WATER", "colour": "#ffffff"})
    assert cutouts.unreadable([white]) == ["p1-t1"]
    pill = P("p1-d1", "drawing", (95, 96, 170, 114), {"fill": "#1f3a93"})
    assert cutouts.unreadable([white, pill]) == []
    assert cutouts.unreadable([P("p1-t2", "text", (100, 100, 160, 110), {"text": "dark", "colour": "#222222"})]) == []


def test_the_svg_keeps_only_what_lies_in_the_cut_its_numbers_rounded():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="100" height="50" viewBox="0 0 100 50">'
           '<defs><path id="font_1_1" d="M.10000001 .20000003L.5123456 .7Z"/><path id="font_1_2" d="M0 0L1 1Z"/>'
           '<clipPath id="clip_9"><path d="M0 0H5V5Z"/></clipPath></defs>'
           '<g><path transform="matrix(1,0,0,-1,-20,561.891234)" d="M30.123456 520.98765L40 530Z" fill="#123456"/>'
           '<path d="M500 500L600 600Z" fill="#000000"/>'
           '<use data-text="A" xlink:href="#font_1_1" transform="matrix(11,0,0,-11,10.123456,20.98765)"/>'
           '<use data-text="B" xlink:href="#font_1_2" transform="matrix(11,0,0,-11,900,20)"/>'
           '<g clip-path="url(#clip_9)"><path d="M700 10L800 20Z"/></g></g></svg>')
    out = cutouts.prune_svg(svg, 100, 50)
    assert "M500" not in out and "M700" not in out and "font_1_2" not in out and "clip_9" not in out
    assert 'id="font_1_1"' in out and "xlink:href=\"#font_1_1\"" in out and "data-text" not in out
    assert "M30.12 520.98L40 530Z" in out and "561.8912)" in out and "10.1234,20.9876)" in out and ".100 .200L.512 .7Z" in out


def _two_lines_page():
    d = pymupdf.open()
    pg = d.new_page(width=400, height=200)
    pg.draw_rect(pymupdf.Rect(40, 40, 260, 90), color=None, fill=(0.1, 0.2, 0.5))     # the unit's panel
    pg.insert_text((50, 60), "Inputs", fontsize=14, color=(1, 1, 1))                   # the unit's white word on it
    pg.insert_text((50, 82), "Capital", fontsize=14, color=(1, 1, 1))
    pg.insert_text((50, 72), "OVERLAPPING", fontsize=9)                                # another block's line between
    return d


def test_a_removed_line_never_takes_a_neighbours_letters_and_shown_lists_what_the_cut_shows():
    d = _two_lines_page()
    lines = _lines(d[0])
    pieces = [P(f"p1-t{k}", "text", tuple(ln["bbox"]), {"text": ln["text"], "colour": "#ffffff" if ln["text"] != "OVERLAPPING" else "#000000"})
              for k, ln in enumerate(lines, 1)]
    panel = P("p1-d1", "drawing", (40, 40, 260, 90), {"fill": "#1a3380"})
    own = [p for p in pieces if p.data["text"] in ("Inputs", "Capital")]
    other = [p for p in pieces if p.data["text"] == "OVERLAPPING"]
    page = pieces + [panel]
    c = cutouts.cut(d, 1, own, [], uid="u", title="t", desc="", page=page, content={other[0].id})
    assert c is not None and c.drawn == "vector"
    assert c.shown == {p.id for p in own} | {"p1-d1"}
    uses = c.svg.count("<use")
    assert len("InputsCapital") <= uses <= len("Inputs Capital") + 1, uses     # every letter of the unit's own words, none of the other's
    assert "Inputs" in c.svg and "Capital" in c.svg and "OVERLAPPING" not in c.svg


def test_vector_art_too_heavy_for_a_page_is_drawn_as_a_picture_under_the_same_text_layer(monkeypatch):
    d = _two_lines_page()
    lines = _lines(d[0])
    own = [P(f"p1-t{k}", "text", tuple(ln["bbox"]), {"text": ln["text"]}) for k, ln in enumerate(lines, 1) if ln["text"] != "OVERLAPPING"]
    monkeypatch.setattr(cutouts, "VECTOR_BUDGET", 10)
    files_seen = {}
    c = cutouts.cut(d, 1, own, [], uid="u", title="t", desc="")
    files_seen.update(c.files)
    assert c.drawn == "picture" and "<image" in c.svg and "{base}cuts/" in c.svg
    assert any(k.endswith((".png", ".jpg")) for k in files_seen)
    assert 'class="v2-text-layer"' in c.svg and "Inputs" in c.svg


def test_a_removed_shape_is_left_out_exactly_and_a_picture_shown_is_named():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="200" height="100" viewBox="0 0 200 100">'
           '<path d="M10 10H60V40H10Z" fill="#6a317f"/><path d="M12 12H58V38H12Z" fill="#ffffff"/>'
           '<path d="M100 10H150V40H100Z" fill="#00a361"/>'
           '<g transform="matrix(.5,0,0,.5,100,50)"><image width="100" height="80" xlink:href="data:image/png;base64,AAAA"/></g></svg>')
    gone = [P("p1-d1", "drawing", (10, 10, 60, 40), {"fill": "#6a317f"})]
    shown = [P("p1-d2", "drawing", (100, 10, 150, 40), {"fill": "#00a361"}), P("p1-i1", "image", (100, 50, 150, 90), {})]
    drop = cutouts.shape_dropper(shown, gone, (0, 0, 200, 100))
    out = cutouts.prune_svg(svg, 200, 100, drop_shape=drop, label_image=lambda b: "Farmers in a wheat field" if cutouts._same(b, (100, 50, 150, 90), 1.5) else None)
    assert "#6a317f" not in out and "#ffffff" not in out and "#00a361" in out      # the other block's box and what lay in it
    assert 'aria-label="Farmers in a wheat field"' in out and "<title>Farmers in a wheat field</title>" in out


def test_a_frame_given_from_elsewhere_on_the_page_does_not_stretch_the_cut():
    own = [P("p1-t1", "text", (40, 240, 120, 250), {"text": "Revenue"}), P("p1-d1", "drawing", (45, 260, 450, 500), {"fill": "#002060"}),
           P("p1-d2", "drawing", (28, 83, 945, 207), {"fill": None})]          # the list's frame, at the top of the slide
    kept, strays = cutouts.trim(own, (31, 232, 471, 516))
    assert [p.id for p in strays] == ["p1-d2"] and [p.id for p in kept] == ["p1-t1", "p1-d1"]
    assert cutouts.trim(own, None) == (own, [])
    far_word = [P("p1-t9", "text", (700, 20, 800, 30), {"text": "Title"})]
    assert cutouts.trim(far_word, (31, 232, 471, 516)) == (far_word, [])   # (words always stay the unit's own)


def test_a_loose_shape_mostly_outside_the_cut_is_taken_out_not_sliced():
    own = [P("p1-t1", "text", (300, 100, 400, 112), {"text": "Pillars"})]
    clip = cutouts.area_of(own, (0, 0, 1200, 800))
    neighbour = P("p1-d1", "drawing", (40, 90, 302, 200), {"fill": "#00a361"})     # the next panel, its edge reaching in
    line = P("p1-d2", "drawing", (296, 105, 420, 106), {"fill": None})           # a rule mostly inside: clipped, kept
    shown, gone, _ = cutouts.split(own + [neighbour, line], own, clip, set())
    assert [p.id for p in gone] == ["p1-d1"] and "p1-d2" in {p.id for p in shown}


def test_a_number_whose_box_meets_its_neighbour_keeps_its_figure_in_the_text_layer():
    a = P("p1-t5", "text", (271.1, 157.0, 303.9, 189.9), {"text": "275", "size": 24})
    b = P("p1-t6", "text", (303.0, 160.0, 360.0, 189.0), {"text": "Hotels", "size": 12})   # its box starts inside the number's
    layer, missed = cutouts.text_layer([a, b], (0, 0, 600, 400), [("f2", "275", (271.1, 157.0, 303.9, 189.9))])
    assert '<tspan data-fig="f2">275</tspan>' in layer and missed == 0


def test_a_tiles_arrow_given_to_the_chart_below_does_not_stretch_its_cut():
    chart = [P("p1-t1", "text", (40, 330, 80, 345), {"text": "VAAP"}), P("p1-t2", "text", (40, 470, 90, 480), {"text": "Q2 FY22"}),
             P("p1-d8", "drawing", (45, 380, 75, 465), {"fill": "#b4c7e7"}), P("p1-d9", "drawing", (95, 360, 125, 465), {"fill": "#002060"})]
    arrow = P("p1-d6", "drawing", (140, 150, 152, 162), {"fill": "#00b050"})          # the tile's ▲, labelled to the chart
    tile = [P("p1-t10", "text", (30, 145, 135, 170), {"text": "4452 cr."}), P("p1-t11", "text", (153, 150, 190, 162), {"text": "12.0%"})]
    away = cutouts.marks_elsewhere(chart + [arrow], chart + [arrow] + tile, {"p1-t10", "p1-t11"})
    assert [p.id for p in away] == ["p1-d6"]
    clip, taken, frames = cutouts.unit_of(chart + [arrow], {}, (0, 0, 960, 540), [], {"p1-t10": "b2", "p1-t11": "b2"},
                                          {p.id: p for p in chart + [arrow] + tile})
    assert clip[1] > 300                                                               # the cut stays on the chart


def test_a_tile_of_a_shown_group_holding_only_removed_words_is_left_out():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="100" viewBox="0 0 300 100">'
           '<path d="M10 10H90V90H10Z" fill="#efe5e8"/><path d="M110 10H190V90H110Z" fill="#efe5e8"/></svg>')
    own = [P("p1-t1", "text", (20, 40, 80, 50), {"text": "Engage"})]
    tile_word = P("p1-t2", "text", (120, 40, 180, 50), {"text": "70+"})              # another block's KPI, shown as HTML
    group = P("p1-d2", "drawing", (10, 10, 190, 90), {"fill": "#efe5e8"})             # one group: the unit's box and the tile
    drop = cutouts.shape_dropper(own + [group], [tile_word], (0, 0, 300, 100))
    out = cutouts.prune_svg(svg, 300, 100, drop_shape=drop)
    assert "M10 10H90" in out and "M110 10H190" not in out


def test_a_running_headers_white_label_left_in_a_cut_doesnt_stop_the_cut():
    # the page's header pill ("Introduction", white on its band) lies inside a whole-page diagram's
    # area; its band is the page's, not the unit's. That decoration word is no word of the unit's,
    # so it never turns a real diagram into loose text; a white word of the unit's own still does
    P = cutouts.Piece
    nav = P("p12-t179", "text", (857, 35, 903, 44), {"text": "Introduction", "colour": "#ffffff"})
    word = P("p12-t5", "text", (100, 100, 160, 110), {"text": "Inputs", "colour": "#ffffff"})
    assert cutouts.unreadable([nav, word], {"p12-t5"}) == ["p12-t5"]
    assert cutouts.unreadable([nav], {"p12-t5"}) == []


def test_a_shared_box_group_backs_the_units_words_but_only_its_own_boxes_are_drawn():
    own = [P("p1-t1", "text", (60, 40, 120, 50), {"text": "General Trade", "colour": "#ffffff"})]
    group = P("p1-d3", "drawing", (50, 30, 300, 90), {"fill": "#1f6f5c"})       # one teal group, labelled to another block
    other_word = P("p1-t2", "text", (210, 40, 290, 50), {"text": "250+ factories", "colour": "#ffffff"})
    shown, gone, _ = cutouts.split(own + [group, other_word], own, cutouts.area_of(own, (0, 0, 400, 200)), {"p1-d3", "p1-t2"})
    assert "p1-d3" in {p.id for p in shown} and cutouts.unreadable(shown, {"p1-t1"}) == []
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 400 200">'
           '<path d="M50 30H130V60H50Z" fill="#1f6f5c"/><path d="M200 30H300V90H200Z" fill="#1f6f5c"/></svg>')
    drop = cutouts.shape_dropper(shown, gone, (0, 0, 400, 200), [group], {"p1-t1"})
    out = cutouts.prune_svg(svg, 400, 200, drop_shape=drop)
    assert "M50 30H130" in out and "M200 30H300" not in out        # the other block's panel is not drawn twice
