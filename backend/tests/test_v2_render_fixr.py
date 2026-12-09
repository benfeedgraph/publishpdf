"""Render fixes (fix round 2, render side): a chart or diagram keeps its own graphic when its labelled
pieces span other blocks (far words shown beside its cut, a neighbour's part given back, a rule across
the next panels left out); the light ground's hidden underlay; the enclosing-diagram rule; a diagram
that is one picture; a scanned page's picture shown once; a row of logos at its printed size; a band
under another block's words; a photo printed in two halves."""

from __future__ import annotations

import io
import re

import pymupdf
import pytest

from app.render import cutouts, site_v2
from app.render import theme as theming

THEME = theming.validate({})
P = cutouts.Piece


def _meta():
    return {"company": "Sample Co", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
            "period_label": "FY2026", "currency": "INR", "reporting_unit": "crore",
            "source_pdf": {"sha256": "5" * 64, "page_count": 1}, "extraction": {}, "version": 1}


def _lines(page) -> dict:
    out = {}
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            text = "".join(sp["text"] for sp in ln["spans"]).strip()
            if text:
                out[text] = [round(v, 2) for v in ln["bbox"]]
    return out


# ------------------------------------------------------------------ far words, a neighbour's part, a stray rule

def _two_charts():
    """Two bar charts side by side, the right one's bars a picture. The label gave the left chart the
    page's unit "(Rs cr.)", printed in the top right corner above the right chart, and the note at
    the page's foot, under a paragraph: stretched over them, the left chart's cut would be refused."""
    d = pymupdf.open()
    pg = d.new_page(width=600, height=400)
    pg.insert_text((40, 40), "Revenue", fontsize=12)
    pg.draw_rect(pymupdf.Rect(50, 100, 90, 200), color=None, fill=(0.2, 0.3, 0.7))
    pg.draw_rect(pymupdf.Rect(130, 70, 170, 200), color=None, fill=(0.2, 0.3, 0.7))
    pg.insert_text((55, 95), "300", fontsize=10)
    pg.insert_text((135, 65), "345", fontsize=10)
    pg.insert_text((60, 215), "Q1", fontsize=10)
    pg.insert_text((140, 215), "Q2", fontsize=10)
    pg.insert_text((330, 40), "Profit", fontsize=12)
    pg.insert_image(pymupdf.Rect(330, 80, 470, 200), stream=_png((180, 80, 50), size=(140, 120), noise=True))   # its bars, a picture
    pg.insert_text((345, 115), "40", fontsize=10)
    pg.insert_text((425, 85), "55", fontsize=10)
    pg.insert_text((350, 215), "H1", fontsize=10)
    pg.insert_text((430, 215), "H2", fontsize=10)
    pg.insert_text((520, 20), "(Rs cr.)", fontsize=10)
    pg.insert_text((40, 300), "Both grew in the year.", fontsize=11)
    pg.insert_text((40, 380), "Revenue includes all taxes.", fontsize=9)
    return d


@pytest.fixture(scope="module")
def two_charts():
    d = _two_charts()
    box = _lines(d[0])
    ids = {}
    text = []
    for k, (t, b) in enumerate(box.items(), 1):
        ids[t] = f"p1-t{k}"
        text.append({"id": f"p1-t{k}", "text": t, "bbox": b, "size": 10})
    drawings = [{"id": "p1-d1", "bbox": [50, 100, 90, 200], "fill": "#334db3"}, {"id": "p1-d2", "bbox": [130, 70, 170, 200], "fill": "#334db3"}]
    xref = d[0].get_images(full=True)[0][0]
    pieces = [{"page": 1, "pieces": {"text": text, "drawings": drawings,
                                     "images": [{"id": "p1-i1", "bbox": [330, 80, 470, 200], "xref": xref, "file": f"images/x{xref}.png"}]}}]
    figures = {}

    def fig(raw, kind="number"):
        fid = f"p1f{len(figures) + 1}"
        figures[fid] = {"id": fid, "raw": raw, "kind": kind, "value": raw if kind == "number" else None,
                        "source": {"page": 1, "bbox": box[raw]}, "method": "text_layer", "confidence": 1.0,
                        "status": "active", "section_id": "s1"}
        return fid
    f = {r: fig(r) for r in ("300", "345", "40", "55")}
    t = ids.__getitem__
    el = lambda s, runs=None: {"runs": runs or [{"t": s}], "ids": [t(s)]}  # noqa: E731
    doc = {
        "schema_version": "2.0", "metadata": _meta(), "figures": figures,
        "pages": [{"page": 1, "width": 600, "height": 400}],
        "sections": [{"id": "s1", "heading": [{"t": "Results"}], "slug": "results", "pages": [1], "blocks": [
            {"id": "s1b1", "type": "page_marker", "page": 1, "ids": [], "source": {"page": 1, "bbox": [0, 0, 600, 400]}},
            {"id": "s1b2", "type": "chart", "chart_kind": "bar_vertical", "title": el("Revenue"), "unit": "Rs cr.",
             "texts": [el("(Rs cr.)")], "notes": [{**el("Revenue includes all taxes."), "type": "paragraph", "role": "note",
                                                   "source": {"page": 1, "bbox": box["Revenue includes all taxes."]}}],
             "categories": [{"name": "Q1", **el("Q1")}, {"name": "Q2", **el("Q2")}], "series": [],
             "points": [{"category": 0, "value": "300", "figure": f["300"], "source": "text_layer", "runs": [{"f": f["300"]}], "ids": [t("300")]},
                        {"category": 1, "value": "345", "figure": f["345"], "source": "text_layer", "runs": [{"f": f["345"]}], "ids": [t("345")]}],
             "ids": [t("Revenue"), t("300"), t("345"), t("Q1"), t("Q2"), t("(Rs cr.)"), t("Revenue includes all taxes."), "p1-d1", "p1-d2"],
             "crop_bbox": [40, 28, 172, 218], "source": {"page": 1, "bbox": [50, 70, 170, 200]}},
            {"id": "s1b3", "type": "chart", "chart_kind": "bar_vertical", "title": el("Profit"),
             "categories": [{"name": "H1", **el("H1")}, {"name": "H2", **el("H2")}], "series": [],
             "points": [{"category": 0, "value": "40", "figure": f["40"], "source": "text_layer", "runs": [{"f": f["40"]}], "ids": [t("40")]},
                        {"category": 1, "value": "55", "figure": f["55"], "source": "text_layer", "runs": [{"f": f["55"]}], "ids": [t("55")]}],
             "ids": [t("Profit"), t("40"), t("55"), t("H1"), t("H2"), "p1-i1"],
             "crop_bbox": [330, 28, 462, 218], "source": {"page": 1, "bbox": [340, 90, 460, 200]}},
            {"id": "s1b4", "type": "paragraph", "role": "paragraph", "runs": [{"t": "Both grew in the year."}],
             "ids": [t("Both grew in the year.")], "source": {"page": 1, "bbox": box["Both grew in the year."]}}]}],
    }
    pdf = d.tobytes()
    files = site_v2.render_report_v2(doc, theme=THEME, pdf_bytes=pdf, pieces=pieces)
    return doc, files["fy2026/annual-report/index.html"].decode(), ids


def test_far_words_of_a_chart_are_shown_beside_its_cut_and_dont_stretch_it(two_charts):
    doc, page, ids = two_charts
    fig = re.search(r'<figure class="v2-unit v2-unit-chart" id="s1b2"[^>]*data-bbox="([^"]+)".*?</figure>', page, re.S)
    assert fig, "the left chart is cut"
    x0, y0, x1, y1 = (float(v) for v in fig.group(1).split(","))
    assert x1 < 330 and y1 < 260                       # its own graphic: not the corner label, not the foot note
    body = fig.group(0)
    assert body.index("(Rs cr.)") < body.index('class="v2-cut-box"') < body.index("Revenue includes all taxes.")
    assert '<p class="v2-far">(Rs cr.)</p>' in body
    # each word once: not in the right chart's cut, not in the left one's
    main = re.sub(r"<details\b.*?</details>", "", page[page.index("<main"):page.index("</main>")], flags=re.S)   # (the folded values table)
    assert main.count("(Rs cr.)") == 1 and main.count("Revenue includes all taxes.") == 1
    assert re.search(r'<figure class="v2-unit v2-unit-chart" id="s1b3"', page)


def test_a_part_of_a_chart_labelled_to_its_neighbour_goes_back_to_its_chart():
    left = [P("p1-t1", "text", (40, 30, 90, 42), {"text": "Farm"}), P("p1-d1", "drawing", (50, 80, 90, 200), {"fill": "#0070c0"}),
            P("p1-t2", "text", (55, 210, 85, 220), {"text": "FY24"})]
    # the right chart's first bar, its value and its year, given to the left chart by its label
    part = [P("p1-d2", "drawing", (330, 90, 370, 200), {"fill": "#0070c0"}), P("p1-t3", "text", (335, 75, 365, 87), {"text": "17.5%"}),
            P("p1-t4", "text", (335, 210, 365, 220), {"text": "FY24"})]
    right = [P("p1-t5", "text", (300, 30, 400, 42), {"text": "Tractor"}), P("p1-d3", "drawing", (400, 70, 440, 200), {"fill": "#002060"}),
             P("p1-t6", "text", (405, 55, 435, 67), {"text": "20.6%"}), P("p1-t7", "text", (405, 210, 435, 220), {"text": "FY25"})]
    blocks = [{"id": "a", "type": "chart", "ids": [p.id for p in left + part], "source": {"page": 1}, "crop_bbox": [40, 30, 90, 220]},
              {"id": "b", "type": "chart", "ids": [p.id for p in right], "source": {"page": 1}, "crop_bbox": [400, 55, 440, 220]}]
    out = site_v2.regroup_units(blocks, {1: left + part + right}, {}, {}, {})
    assert {p.id for p in out["a"]["own"]} == {p.id for p in left}
    assert {p.id for p in part} <= {p.id for p in out["b"]["own"]}
    assert out["a"]["moved_out"] == {p.id: "b" for p in part} and out["a"]["far"] == []


def test_a_rule_running_across_the_next_panels_leaves_the_chart():
    rule = P("p1-d9", "drawing", (20, 60, 900, 61), {"stroke": "#999999"})       # one path: the underline of three panel titles
    a = [P("p1-t1", "text", (30, 40, 120, 55), {"text": "Auto"}), P("p1-d1", "drawing", (40, 80, 100, 200), {"fill": "#0070c0"}),
         P("p1-t2", "text", (45, 210, 95, 222), {"text": "2,223"}), rule]
    b = [P("p1-t3", "text", (330, 40, 420, 55), {"text": "TechM"}), P("p1-d2", "drawing", (340, 80, 400, 200), {"fill": "#0070c0"}),
         P("p1-t4", "text", (345, 210, 395, 222), {"text": "335"})]
    blocks = [{"id": "a", "type": "chart", "ids": [p.id for p in a], "source": {"page": 1}, "crop_bbox": [20, 40, 900, 222]},
              {"id": "b", "type": "chart", "ids": [p.id for p in b], "source": {"page": 1}, "crop_bbox": [330, 40, 420, 222]}]
    out = site_v2.regroup_units(blocks, {1: a + b}, {}, {}, {})
    assert "p1-d9" not in {p.id for p in out["a"]["own"]} and {"p1-t1", "p1-d1", "p1-t2"} <= {p.id for p in out["a"]["own"]}
    assert "b" not in out                                                            # the right chart is left as it is


def test_a_unit_whose_pieces_span_nobody_else_is_left_as_it_is():
    a = [P("p1-t1", "text", (30, 40, 120, 55), {"text": "Revenue"}), P("p1-d1", "drawing", (40, 80, 100, 200), {"fill": "#0070c0"}),
         P("p1-t2", "text", (500, 380, 590, 392), {"text": "Source: company"})]          # far, but over nobody's words
    blocks = [{"id": "a", "type": "chart", "ids": [p.id for p in a], "source": {"page": 1}, "crop_bbox": [30, 40, 120, 200]}]
    assert site_v2.regroup_units(blocks, {1: a}, {}, {}, {}) == {}


# ------------------------------------------------------------------ the light ground and what lies under it

def test_what_the_pdf_paints_under_the_light_ground_goes_with_it():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100" viewBox="0 0 200 100">'
           '<clipPath id="c1"><path d="M0 0H200V100H0Z"/></clipPath>'
           '<path d="M0 0H120V100H0Z" fill="#00153e"/>'                                  # a dark band, under the ground
           '<path d="M0 0H200V100H0Z" fill="#fdfdfd"/>'                                  # the page's light ground
           '<path d="M20 20H60V80H20Z" fill="#00153e"/></svg>')                          # a bar, over it
    out = cutouts.drop_ground(svg, 200, 100)
    assert 'M0 0H120V100H0Z' not in out and 'fill="#fdfdfd"' not in out
    assert 'M20 20H60V80H20Z' in out and '<path d="M0 0H200V100H0Z"/>' in out      # the bar and the clip path stay


def test_a_see_through_ground_keeps_what_lies_under_it():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100" viewBox="0 0 200 100">'
           '<path d="M0 0H120V100H0Z" fill="#00153e"/>'
           '<path d="M0 0H200V100H0Z" fill="#fdfdfd" fill-opacity=".5"/></svg>')
    assert 'M0 0H120V100H0Z' in cutouts.drop_ground(svg, 200, 100)


# ------------------------------------------------------------------ the enclosing-diagram rule

def _diagram(bid, pieces, title_ids=()):
    return {"id": bid, "type": "diagram", "ids": [p.id for p in pieces], "source": {"page": 1},
            "title": {"runs": [{"t": "x"}], "ids": list(title_ids)} if title_ids else None}


def test_a_diagram_with_its_own_title_outside_the_larger_one_is_not_a_part_of_it():
    outer = [P("p1-t1", "text", (30, 40, 400, 55), {"text": "Awards"}), P("p1-i1", "image", (30, 60, 80, 330), {}),
             P("p1-i2", "image", (350, 60, 400, 330), {})]
    award = [P("p1-t2", "text", (120, 250, 300, 262), {"text": "Best hotels in the world"})]
    name = P("p1-t3", "text", (120, 360, 300, 372), {"text": "The Gold List"})          # its own title, under the larger one
    pp = {1: outer + award + [name]}
    blocks = [_diagram("o", outer), _diagram("i", award + [name], [name.id])]
    assert site_v2._inner_diagrams(blocks, pp) == {}
    blocks = [_diagram("o", outer), _diagram("i", award)]                               # no title of its own: a part
    assert site_v2._inner_diagrams(blocks, pp) == {"i": "o"}


# ------------------------------------------------------------------ pictures

def test_a_diagram_that_is_one_picture_has_its_file_fetched():
    doc = site_v2.normalise({"schema_version": "2.0", "metadata": _meta(), "figures": {}, "pages": [{"page": 1}],
                             "sections": [{"id": "s1", "heading": [{"t": "A"}], "blocks": [
                                 {"id": "s1b1", "type": "diagram", "diagram_kind": "other_diagram", "nodes": [],
                                  "images": [{"id": "p1-i1", "file": "images/x121.png", "bbox": [0, 0, 10, 10]}],
                                  "ids": ["p1-i1"], "source": {"page": 1, "bbox": [0, 0, 10, 10]}}]}]})
    assert ("images/x121.png", site_v2.bundle_path("images/x121.png")) in site_v2.picture_files(doc)
    assert site_v2.picture_files(doc, candidates=False) == []


def _png(colour, size=(120, 40), noise=False) -> bytes:
    from PIL import Image
    im = Image.new("RGB", size, colour)
    if noise:
        import random
        rnd = random.Random(3)
        px = im.load()
        for x in range(size[0]):
            for y in range(size[1]):
                v = rnd.randint(0, 255)
                px[x, y] = (v, 255 - v, (v * 7) % 255)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_a_band_under_another_blocks_words_is_not_shown_on_its_own_but_a_photo_is():
    words = P("p1-t1", "text", (20, 10, 100, 25), {"text": "Digital-First Portfolio"})
    pp = {1: [words]}
    b = {"id": "s1b2", "type": "image", "ids": ["p1-i1"], "source": {"page": 1}}
    im = {"key": "images/x1.png", "file": "images/x1.png", "bbox": [0, 0, 120, 40]}
    assert site_v2.band_under_words(b, im, pp, _png((10, 30, 90)))
    assert not site_v2.band_under_words(b, im, pp, _png((10, 30, 90), noise=True))      # a photo with words on it stays
    assert not site_v2.band_under_words(b, im, {1: []}, _png((10, 30, 90)))            # no words on it: not this rule's


def test_a_photo_printed_in_two_halves_is_shown_whole():
    half = P("p1-i7", "image", (573, 338, 775, 505), {"file": "images/x418.jpeg", "xref": 418})
    doc = site_v2.normalise({"schema_version": "2.0", "metadata": _meta(), "figures": {},
                             "pages": [{"page": 1, "width": 960, "height": 540, "decoration_ids": ["p1-i7"]}],
                             "sections": [{"id": "s1", "heading": [{"t": "A"}], "blocks": [
                                 {"id": "s1b1", "type": "image", "image_kind": "photo",
                                  "images": [{"id": "p1-i5", "file": "images/x415.jpeg", "bbox": [775, 338, 952, 505]}],
                                  "ids": ["p1-i5"], "source": {"page": 1, "bbox": [775, 338, 952, 505]}}]}]})
    images = {"images/x418.jpeg": b"jpeg-bytes"}
    site_v2.join_pictures(doc, {1: [half, P("p1-i5", "image", (775, 338, 952, 505), {"file": "images/x415.jpeg"})]}, b"", images)
    files = doc["sections"][0]["blocks"][0]["files"]
    assert [f["key"] for f in files] == ["images/x418.jpeg", "images/x415.jpeg"]
    assert site_v2.picture_group(files)["w"] == pytest.approx(952 - 573)


def test_a_row_of_logos_in_a_gallery_is_shown_at_its_printed_share():
    grp = site_v2.picture_group([{"file": "a.png", "bbox": [63, 554, 300, 600]}, {"file": "b.png", "bbox": [300, 554, 529, 600]}])
    assert site_v2.group_share(grp, 595.28) == pytest.approx(78.3, abs=0.1)
    assert site_v2.group_share(grp, None) is None


# ------------------------------------------------------------------ a scanned page

def test_a_scanned_page_shows_its_picture_once_and_its_read_text_as_its_text_layer():
    doc = {"schema_version": "2.0", "metadata": _meta(), "figures": {},
           "pages": [{"page": 1, "width": 960, "height": 540, "read_from_picture": "no text layer"}],
           "sections": [{"id": "s1", "heading": [{"t": "Key Messages"}], "pages": [1], "blocks": [
               {"id": "s1b1", "type": "page_marker", "page": 1, "ids": [], "source": {"page": 1, "bbox": [0, 0, 960, 540]}},
               {"id": "s1b2", "type": "heading", "level": 2, "runs": [{"t": "Strong performance"}], "ids": [],
                "read_from_picture": True, "source": {"page": 1, "bbox": [0, 0, 960, 540]}},
               {"id": "s1b3", "type": "paragraph", "role": "paragraph", "runs": [{"t": "Farm leading the way"}], "ids": [],
                "read_from_picture": True, "source": {"page": 1, "bbox": [0, 0, 960, 540]}},
               {"id": "s1b4", "type": "image", "image_kind": "other_image", "ids": ["p1-i1"], "alt": "",
                "images": [{"id": "p1-i1", "file": "images/x18.jpeg", "bbox": [0, 0, 960, 540]}],
                "source": {"page": 1, "bbox": [0, 0, 960, 540]}}]}]}
    files = site_v2.render_report_v2(doc, theme=THEME, images={"images/x18.jpeg": _png((200, 200, 200), noise=True)})
    page = files["fy2026/annual-report/index.html"].decode()
    main = page[page.index("<main"):]
    assert main.count("x18.jpeg") == 1
    pic, layer = main.index("x18.jpeg"), main.index('v2-scan-text"')
    assert pic < layer < main.rindex("Strong performance") and main.index("Farm leading the way") > layer
    assert main.count("Farm leading the way") == 1


def test_a_banner_given_to_a_chart_but_holding_its_neighbours_title_goes_to_the_neighbour():
    chart = [P("p1-t1", "text", (100, 270, 160, 285), {"text": "Revenue"}), P("p1-d1", "drawing", (100, 290, 490, 500), {"fill": "#ffffff"}),
             P("p1-d2", "drawing", (130, 330, 430, 460), {"fill": "#b4c7e7"}), P("p1-t2", "text", (130, 470, 160, 482), {"text": "FY20"})]
    banner = P("p1-i3", "image", (530, 264, 860, 306), {})                       # labelled to the chart
    title = P("p1-t3", "text", (547, 275, 849, 291), {"text": "Digital-First Portfolio", "colour": "#ffffff"})
    blocks = [{"id": "a", "type": "chart", "ids": [p.id for p in chart] + ["p1-i3"], "source": {"page": 1},
               "crop_bbox": [100, 264, 860, 500]},
              {"id": "b", "type": "diagram", "ids": ["p1-t3"], "source": {"page": 1}, "crop_bbox": [547, 275, 849, 291]}]
    out = site_v2.regroup_units(blocks, {1: chart + [banner, title]}, {}, {}, {})
    assert "p1-i3" in {p.id for p in out["b"]["own"]} and out["a"]["moved_out"].get("p1-i3") == "b"
    # a logo of the chart's own printed under the banner, by nothing else of the chart's: the banner
    # holds it in the chart's cut, as before (nothing it shows is lost)
    logo = P("p1-i5", "image", (570, 320, 680, 380), {})
    blocks[0]["ids"].append("p1-i5")
    out = site_v2.regroup_units(blocks, {1: chart + [banner, title, logo]}, {}, {}, {})
    assert "p1-i3" not in {p.id for p in (out.get("b") or {"own": []})["own"]}


def test_cuts_printed_side_by_side_are_one_row_and_the_next_row_starts_below():
    def unit(bid, bbox):
        return {"b": {"id": bid, "type": "chart", "cutout": {"page": 5, "bbox": ",".join(str(v) for v in bbox), "share": 30.0}},
                "marker": None, "page": 5}
    para = {"b": {"id": "p", "type": "paragraph"}, "marker": None, "page": 5}
    s = {"plan": [unit("a", (30, 82, 317, 272)), unit("b", (341, 82, 630, 275)), unit("c", (649, 82, 937, 272)),
                  unit("d", (31, 301, 318, 495)), unit("e", (343, 302, 630, 495)), para, unit("f", (650, 302, 939, 495))]}
    site_v2._rows(s)
    rows = [[b["id"] for b in it["row"]] if it.get("row") else it["b"]["id"] for it in s["plan"]]
    assert rows == [["a", "b", "c"], ["d", "e"], "p", "f"]          # text between cuts keeps its place


def test_a_row_of_small_cuts_printed_close_together_is_no_wider_than_their_printed_span():
    # two product shots printed side by side in one panel of a slide, the second a little way right of
    # the first: the row is as wide as their printed span at the scale they show at most, each cell no
    # wider than its cut, the room left over between them (never the second pushed to the column's end)
    def unit(bid, bbox, mx):
        return {"b": {"id": bid, "type": "image", "cutout": {"page": 10, "bbox": ",".join(str(v) for v in bbox),
                                                              "share": 15.0, "max": mx}}, "marker": None, "page": 10}
    s = {"plan": [unit("gravies", (660.94, 256.18, 806.84, 393.91), 233), unit("snacks", (819.34, 256.0, 943.52, 382.53), 199),
                  unit("farmland", (660.10, 402.94, 805.10, 520.53), 232), unit("sunbean", (841.36, 385.90, 929.12, 516.32), 140)]}
    site_v2._rows(s)
    assert [[b["id"] for b in it["row"]] for it in s["plan"]] == [["gravies", "snacks"], ["farmland", "sunbean"]]
    assert [it["row_max"] for it in s["plan"]] == [453, 431]          # (943.52 - 660.94) and (929.12 - 660.10) x 1.6
    # (cuts printed overlapping a little: never less than their widest showing and the gap between them)
    t = {"plan": [unit("a", (100, 100, 300, 200), 320), unit("b", (260, 100, 460, 200), 320)]}
    site_v2._rows(t)
    assert t["plan"][0]["row_max"] == 320 + 320 + site_v2.ROW_GAP
    css = site_v2.V2_CSS
    assert "max-width:var(--rw,none)" in css and "justify-content:space-between" in css and "max-width:var(--m,none)" in css


def test_a_scanned_pages_read_text_stays_in_report_md():
    doc = {"schema_version": "2.0", "metadata": _meta(), "figures": {},
           "pages": [{"page": 1, "width": 960, "height": 540, "read_from_picture": "no text layer"}],
           "sections": [{"id": "s1", "heading": [{"t": "Key Messages"}], "pages": [1], "blocks": [
               {"id": "s1b2", "type": "paragraph", "role": "paragraph", "runs": [{"t": "Farm leading the way"}], "ids": [],
                "read_from_picture": True, "source": {"page": 1, "bbox": [0, 0, 960, 540]}},
               {"id": "s1b4", "type": "image", "image_kind": "other_image", "ids": ["p1-i1"], "alt": "",
                "images": [{"id": "p1-i1", "file": "images/x18.jpeg", "bbox": [0, 0, 960, 540]}],
                "source": {"page": 1, "bbox": [0, 0, 960, 540]}}]}]}
    files = site_v2.render_report_v2(doc, theme=THEME, images={"images/x18.jpeg": _png((200, 200, 200), noise=True)})
    assert "Farm leading the way" in files["fy2026/annual-report/report.md"].decode()
