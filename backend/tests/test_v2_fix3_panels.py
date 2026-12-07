"""Fix round 3, panels: a collage panel (a ground, the area under a banded heading, a grid of pictures
set edge to edge, award cards dealt each other's pictures) is cut whole as printed; a stepped "table"
is cut as printed; a slice of a neighbouring dark panel leaves a cut's edge; a diagram left with only
its title is a title; one picture set twice side by side shows twice."""

from __future__ import annotations

import io

import pymupdf

from app.render import cutouts, site_v2

P = cutouts.Piece


def _photo(size=(240, 210)) -> bytes:
    from PIL import Image
    import random
    im = Image.new("RGB", size, (220, 230, 200))
    px = im.load()
    rnd = random.Random(5)
    for x in range(size[0]):
        for y in range(size[1]):
            v = rnd.randint(190, 240)
            px[x, y] = (v, v + 10 if v < 245 else v, v - 20)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()

# ------------------------------------------------------------------ collage panels: one cut each

def _doc(blocks: list[dict], page=(595.0, 842.0), hf=()) -> dict:
    return {"pages": [{"page": 1, "width": page[0], "height": page[1], "header_footer_ids": list(hf)}],
            "sections": [{"id": "s1", "heading_ids": ["p1-t1"], "blocks": blocks}], "figures": {}}


def _blk(bid, typ, ids, **kw):
    return {"id": bid, "type": typ, "ids": ids, "source": {"page": 1, "bbox": [0, 0, 1, 1]}, **kw}


def _pic(pid, box):
    return P(pid, "image", box, {"xref": 1})


def _txt(pid, box, text):
    return P(pid, "text", box, {"text": text})


def test_a_banded_headings_panel_of_brand_pictures_and_captions_is_one_cut():
    """Under "Personal Care" (its words on a band): three brands, each its logo, packs and caption,
    labelled as three picture blocks and a loose caption: one unit, every block in it once. The next
    banded heading ends the panel; its running text is no part of it."""
    pieces = [_txt("p1-t1", (40, 60, 300, 80), "Brands"), P("p1-d1", "drawing", (40, 100, 550, 122), {"fill": "#3790cc"}),
              _txt("p1-t2", (50, 102, 160, 120), "Personal Care"),
              _pic("p1-i1", (50, 140, 90, 170)), _pic("p1-i2", (100, 130, 300, 230)), _txt("p1-t3", (100, 235, 300, 247), "A wash brand"),
              _pic("p1-i3", (330, 130, 540, 230)), _txt("p1-t4", (330, 235, 540, 247), "A soap range"),
              _pic("p1-i4", (100, 270, 300, 370)), _txt("p1-t5", (100, 375, 300, 387), "A cleaner"),
              P("p1-d2", "drawing", (40, 560, 550, 582), {"fill": "#c83a37"}), _txt("p1-t7", (50, 562, 160, 580), "Matches"),
              _txt("p1-t6", (40, 600, 500, 615), "The year in review was good.")]
    blocks = [_blk("s1b1", "heading", ["p1-t2"], level=2),
              _blk("s1b2", "image", ["p1-i1", "p1-i2", "p1-t3"], image_kind="other_image"),
              _blk("s1b3", "image", ["p1-i3", "p1-t4"], image_kind="other_image"),
              _blk("s1b4", "image", ["p1-i4"], image_kind="other_image"),
              _blk("s1b5", "paragraph", ["p1-t5"], role="caption"),
              _blk("s1b6", "heading", ["p1-t7"], level=2), _blk("s1b7", "paragraph", ["p1-t6"], role="paragraph")]
    doc = _doc(blocks)
    units: dict = {}
    site_v2.plan_collages(doc, {1: pieces}, units, set())
    assert list(units) == ["s1b2"] and units["s1b2"]["region"] == "band"
    assert [b.get("taken_into") for b in blocks] == [None, None, "s1b2", "s1b2", "s1b2", None, None]
    assert {p.id for p in units["s1b2"]["own"]} >= {"p1-i1", "p1-i2", "p1-i3", "p1-i4", "p1-t3", "p1-t4", "p1-t5"}


def test_a_panel_holding_running_text_is_no_collage():
    pieces = [P("p1-d1", "drawing", (40, 100, 550, 122), {"fill": "#3790cc"}), _txt("p1-t2", (50, 102, 160, 120), "Personal Care"),
              _pic("p1-i1", (50, 130, 200, 230)), _pic("p1-i2", (220, 130, 380, 230)), _pic("p1-i3", (400, 130, 540, 230)),
              _txt("p1-t3", (50, 240, 540, 252), "We grew the brands in every market we serve this year.")]
    blocks = [_blk("s1b1", "heading", ["p1-t2"], level=2), _blk("s1b2", "image", ["p1-i1"], image_kind="photo"),
              _blk("s1b3", "image", ["p1-i2", "p1-i3"], image_kind="photo"), _blk("s1b4", "paragraph", ["p1-t3"], role="paragraph")]
    units: dict = {}
    site_v2.plan_collages(_doc(blocks), {1: pieces}, units, set())
    assert units == {} and not any(b.get("taken_into") for b in blocks)


def test_a_picture_grid_grows_to_the_block_holding_its_second_row_and_is_one_cut():
    """A 4 x 2 grid of ads, the first row's photos labelled one by one, the second row with the logo
    strip under it labelled as one diagram: one unit, led by the first photo (the grid in row order)."""
    row1 = [_pic(f"p1-i{k}", (300 + 165 * k, 0, 460 + 165 * k, 177)) for k in range(4)]
    row2 = [_pic(f"p1-i{k + 4}", (300 + 165 * k, 180, 460 + 165 * k, 357)) for k in range(4)]
    logos = [_pic(f"p1-i{k + 8}", (310 + 70 * k, 370, 360 + 70 * k, 400)) for k in range(5)]
    pieces = row1 + row2 + logos + [_txt("p1-t1", (40, 260, 200, 290), "Others"), _txt("p1-t2", (40, 400, 200, 415), "Revenue: +16%")]
    blocks = [_blk("s1b1", "table", ["p1-t2"]), _blk("s1b2", "image", ["p1-i0"], image_kind="product_photo"),
              _blk("s1b3", "diagram", [p.id for p in row2 + logos], diagram_kind="framework_boxes", nodes=[]),
              *[_blk(f"s1b{4 + k}", "image", [f"p1-i{k}"], image_kind="product_photo") for k in (1, 2, 3)]]
    units: dict = {}
    site_v2.plan_collages(_doc(blocks, page=(960, 540)), {1: pieces}, units, set())
    assert list(units) == ["s1b2"] and units["s1b2"]["region"] == "grid"
    assert [b.get("taken_into") for b in blocks] == [None, None, "s1b2", "s1b2", "s1b2", "s1b2"]


def test_a_diagram_left_with_only_its_title_is_a_title():
    assert site_v2._title_only({"type": "diagram", "ids": ["p1-t9", "p1-d3"], "nodes": [{"ids": []}, {"runs": []}]})
    assert not site_v2._title_only({"type": "diagram", "ids": ["p1-t9", "p1-i3"], "nodes": []})
    assert not site_v2._title_only({"type": "diagram", "ids": ["p1-t9"], "nodes": [{"ids": ["p1-t10"]}]})


# ------------------------------------------------------------------ a neighbouring panel's slice off a cut's edge

def test_a_slice_of_the_dark_side_panel_painted_over_the_cuts_edge_is_left_out():
    d = pymupdf.open()
    pg = d.new_page(width=960, height=540)
    pg.insert_image(pymupdf.Rect(243, 370, 322, 408), stream=_photo((79, 38)))      # under the panel, mostly
    pg.insert_image(pymupdf.Rect(330, 360, 900, 420), stream=_photo((570, 60)))
    pg.draw_rect(pymupdf.Rect(0, 0, 300, 540), color=None, fill=(0, 0.08, 0.24))   # the navy side panel, on top
    pg.insert_text((40, 300), "Others", fontsize=20, color=(1, 1, 1))
    data = d.tobytes()
    src = pymupdf.open(stream=data, filetype="pdf")
    own = [P("p1-i1", "image", (243, 370, 322, 408), {"xref": 1}), P("p1-i2", "image", (330, 360, 900, 420), {"xref": 2})]
    page = own + [P("p1-d1", "drawing", (0, 0, 300, 540), {"fill": "#00143d"}), P("p1-t1", "text", (40, 280, 120, 305), {"text": "Others"})]
    clip = (241.0, 358.0, 902.0, 422.0)
    got = cutouts.trim_slices(src, 1, clip, own, [page[3]], {p.id for p in own}, page)
    assert got[0] == 300 and got[1:] == clip[1:]
    # a strip where the unit's own words lie on the panel shows them: it stays
    page2 = page + [P("p1-t2", "text", (250, 380, 295, 395), {"text": "AIM"})]
    pg.insert_text((252, 392), "AIM", fontsize=12, color=(1, 1, 1))
    src2 = pymupdf.open(stream=d.tobytes(), filetype="pdf")
    own2 = own + [page2[-1]]
    assert cutouts.trim_slices(src2, 1, clip, own2, [page[3]], {p.id for p in own2}, page2) == clip


def test_headings_stacked_in_a_ground_head_panels_of_their_own_but_a_header_row_is_the_grids():
    ground = [P("p1-d1", "drawing", (50, 100, 300, 700), {"fill": "#f2e6c9"}), P("p1-d2", "drawing", (300, 100, 550, 700), {"fill": "#f2d9c9"})]
    pics = [_pic(f"p1-i{k}", (60 + 160 * (k % 3), 150 + 250 * (k // 3), 200 + 160 * (k % 3), 300 + 250 * (k // 3))) for k in range(6)]
    # two panels, one heading over each, one under the other: no collage
    stacked = [_txt("p1-t2", (60, 110, 300, 130), "Convenience"), _txt("p1-t3", (60, 360, 300, 380), "Customisation")]
    blocks = [_blk("s1b1", "heading", ["p1-t2"], level=2), _blk("s1b2", "image", ["p1-i0", "p1-i1", "p1-i2"], image_kind="photo"),
              _blk("s1b3", "heading", ["p1-t3"], level=2), _blk("s1b4", "image", ["p1-i3", "p1-i4", "p1-i5"], image_kind="photo")]
    units: dict = {}
    site_v2.plan_collages(_doc(blocks), {1: ground + pics + stacked}, units, set())
    assert units == {}
    # the grid's column names, in one row over it: one collage
    row = [_txt("p1-t2", (60, 110, 200, 130), "Nature"), _txt("p1-t3", (220, 110, 360, 130), "People")]
    blocks = [_blk("s1b1", "heading", ["p1-t2"], level=3), _blk("s1b2", "heading", ["p1-t3"], level=3),
              _blk("s1b3", "image", ["p1-i0", "p1-i1", "p1-i2"], image_kind="photo"), _blk("s1b4", "image", ["p1-i3", "p1-i4", "p1-i5"], image_kind="photo")]
    units = {}
    site_v2.plan_collages(_doc(blocks), {1: ground + pics + row}, units, set())
    assert list(units) == ["s1b3"] and units["s1b3"]["region"] == "ground"


def test_award_cards_dealt_each_others_laurels_are_one_cut():
    """Three award cards (laurel picture + year + name), the labels giving each card the next one's
    laurel: one composition, cut whole."""
    pieces, blocks = [], []
    for k in range(3):
        x = 40 + 200 * k
        pieces += [_pic(f"p1-i{k}", (x, 80, x + 120, 180)), _txt(f"p1-t{2 * k + 2}", (x + 20, 100, x + 100, 112), "2022"),
                   _txt(f"p1-t{2 * k + 3}", (x + 20, 140, x + 100, 152), f"Best Hotel {'ABC'[k]}")]
    for k in range(3):
        laurel = f"p1-i{(k + 1) % 3}"
        blocks.append(_blk(f"s1b{k + 1}", "diagram", [f"p1-t{2 * k + 2}", f"p1-t{2 * k + 3}", laurel], diagram_kind="other_diagram",
                           nodes=[{"ids": [f"p1-t{2 * k + 2}"]}]))
    units: dict = {}
    site_v2.plan_collages(_doc(blocks, page=(960, 540)), {1: pieces}, units, set())
    assert list(units) == ["s1b1"] and units["s1b1"]["region"] == "cards"
    assert [b.get("taken_into") for b in blocks] == [None, "s1b1", "s1b1"]


def test_a_table_whose_rows_each_fill_one_cell_stepping_across_is_cut_as_printed():
    cell = lambda t: {"runs": [{"t": t}], "ids": ["x"]}  # noqa: E731
    empty = {"runs": [], "ids": []}
    stepped = {"type": "table", "page_groups": [{"rows": [{"cells": [cell("28% 2000"), empty, empty]},
                                                          {"cells": [empty, cell("31% 2010"), empty]},
                                                          {"cells": [empty, empty, cell("35% 2020")]}]}]}
    assert site_v2._stepped_table(stepped)
    data = {"type": "table", "page_groups": [{"rows": [{"cells": [cell("Revenue"), cell("120")]},
                                                       {"cells": [cell("Profit"), cell("40")]},
                                                       {"cells": [cell("Tax"), cell("9")]}]}]}
    assert not site_v2._stepped_table(data)
    one_column = {"type": "table", "page_groups": [{"rows": [{"cells": [cell("a"), empty]}, {"cells": [cell("b"), empty]},
                                                             {"cells": [cell("c"), empty]}]}]}
    assert not site_v2._stepped_table(one_column)


def test_one_picture_set_twice_side_by_side_shows_twice_but_stacked_on_itself_once():
    b = {"images": [{"file": "images/x495.png", "bbox": [341, 665, 385, 748]},
                    {"file": "images/x495.png", "bbox": [367, 665, 411, 748]},      # beside it, overlapping a little
                    {"file": "images/x496.png", "bbox": [399, 661, 449, 750]},
                    {"file": "images/x496.png", "bbox": [400, 661, 449, 750]}]}     # over itself
    assert [im["key"] for im in site_v2._pics(b)] == ["images/x495.png", "images/x495.png", "images/x496.png"]


def test_a_grid_holding_the_pages_title_or_ground_is_the_slide_not_a_panel():
    """A slide's photos laid edge to edge, a full-page background picture behind them and the title
    on top: the background is no grid cell, and an area holding the title is the slide itself."""
    ground = _pic("p1-i9", (0, 0, 960, 540))
    pics = [_pic(f"p1-i{k}", (40 + 300 * k, 100, 330 + 300 * k, 300)) for k in range(3)]
    title = _txt("p1-t1", (40, 20, 400, 50), "Innovations")
    blocks = [_blk(f"s1b{k + 1}", "image", [f"p1-i{k}"], image_kind="photo") for k in range(3)]     # (the ground: decoration)
    units: dict = {}
    site_v2.plan_collages(_doc(blocks, page=(960, 540)), {1: [ground, title] + pics}, units, set())
    assert list(units) == ["s1b1"] and units["s1b1"]["region"] == "grid"
    assert max(p.bbox[3] for p in units["s1b1"]["own"]) <= 300        # the page's ground is not in it
    # the photos run up under the title: the area holds the title — no panel
    pics2 = [_pic(f"p1-i{k}", (40 + 300 * k, 10, 330 + 300 * k, 300)) for k in range(3)]
    units = {}
    blocks = [_blk(f"s1b{k + 1}", "image", [f"p1-i{k}"], image_kind="photo") for k in range(3)]
    site_v2.plan_collages(_doc(blocks, page=(960, 540)), {1: [title] + pics2}, units, set())
    assert units == {}


def test_another_blocks_stray_shape_in_a_panel_does_not_stop_it():
    """Award cards with a table under them whose labels took the cards' ribbon lines: the cards are
    still one cut; the ribbons stay the table's."""
    pieces, blocks = [], []
    for k in range(3):
        x = 40 + 200 * k
        pieces += [_pic(f"p1-i{k}", (x, 80, x + 120, 180)), _txt(f"p1-t{2 * k + 2}", (x + 20, 100, x + 100, 112), "2022"),
                   _txt(f"p1-t{2 * k + 3}", (x + 20, 140, x + 100, 152), f"Best Hotel {'ABC'[k]}")]
        blocks.append(_blk(f"s1b{k + 1}", "diagram", [f"p1-t{2 * k + 2}", f"p1-t{2 * k + 3}", f"p1-i{(k + 1) % 3}"],
                           diagram_kind="other_diagram", nodes=[{"ids": [f"p1-t{2 * k + 2}"]}]))
    pieces += [P("p1-d1", "drawing", (60, 170, 150, 172), {"fill": "#4472c4"}), _txt("p1-t9", (40, 300, 500, 315), "Other awards")]
    blocks.append(_blk("s1b4", "table", ["p1-t9", "p1-d1"]))
    units: dict = {}
    site_v2.plan_collages(_doc(blocks, page=(960, 540)), {1: pieces}, units, set())
    assert list(units) == ["s1b1"] and blocks[3].get("taken_into") is None


def test_a_panels_cut_led_by_a_logo_is_no_member_of_the_logo_row_before_it():
    from app.render import theme as theming
    d = pymupdf.open()
    pg = d.new_page(width=960, height=540)
    pg.insert_image(pymupdf.Rect(10, 10, 300, 50), stream=_photo((290, 40)))        # a header logo
    for k in range(4):
        pg.insert_image(pymupdf.Rect(40 + 220 * k, 100, 250 + 220 * k, 200), stream=_photo((210, 100)))
    pg.insert_text((40, 300), "Fine dining across the country.", fontsize=11)
    data = d.tobytes()
    xs = [im[0] for im in d[0].get_images(full=True)]
    imgs = [{"id": "p1-i1", "bbox": [10, 10, 300, 50], "xref": xs[0], "file": f"images/x{xs[0]}.png"}] + \
        [{"id": f"p1-i{k + 2}", "bbox": [40 + 220 * k, 100, 250 + 220 * k, 200], "xref": xs[k + 1], "file": f"images/x{xs[k + 1]}.png"}
         for k in range(4)]
    text = [{"id": "p1-t1", "text": "Fine dining across the country.", "bbox": [40, 290, 260, 302], "size": 11}]
    blk = lambda bid, ids: {"id": bid, "type": "image", "image_kind": "logo", "ids": ids, "images": [  # noqa: E731
        {"id": i, "file": next(m["file"] for m in imgs if m["id"] == i), "bbox": next(m["bbox"] for m in imgs if m["id"] == i)} for i in ids],
        "source": {"page": 1, "bbox": [0, 0, 1, 1]}}
    doc = {"schema_version": "2.0", "figures": {},
           "metadata": {"company": "Sample Co", "report_type": "annual_report", "fiscal_year": 2026, "period": "fy",
                        "period_label": "FY2026", "currency": "INR", "reporting_unit": "crore",
                        "source_pdf": {"sha256": "5" * 64, "page_count": 1}, "extraction": {}, "version": 1},
           "pages": [{"page": 1, "width": 960, "height": 540}],
           "sections": [{"id": "s1", "heading": [{"t": "Cuisines"}], "slug": "cuisines", "pages": [1], "blocks": [
               {"id": "s1b1", "type": "page_marker", "page": 1, "ids": [], "source": {"page": 1, "bbox": [0, 0, 960, 540]}},
               blk("s1b2", ["p1-i1"]), blk("s1b3", ["p1-i2"]), blk("s1b4", ["p1-i3"]), blk("s1b5", ["p1-i4", "p1-i5"]),
               {"id": "s1b6", "type": "paragraph", "role": "paragraph", "runs": [{"t": "Fine dining across the country."}],
                "ids": ["p1-t1"], "source": {"page": 1, "bbox": [40, 290, 260, 302]}}]}]}
    pieces = [{"page": 1, "pieces": {"text": text, "images": imgs, "drawings": []}}]
    files = site_v2.render_report_v2(doc, theme=theming.validate({}), pdf_bytes=data, pieces=pieces)
    page = files["fy2026/annual-report/index.html"].decode()
    main = page[page.index("<main"):page.index("</main>")]
    assert 'id="s1b3"' in main and "v2-unit" in main.split('id="s1b3"')[0][-200:]       # the grid is a cut
    gal = main.split('<div class="v2-gallery')
    assert all('id="s1b3"' not in g.split("</div>")[0] for g in gal[1:])                 # not inside the logo row


def test_a_cut_keeps_to_the_light_ground_it_sits_on():
    """Photos on a near-white panel that starts 4 pt into the cut, under a header band: the strip
    above the panel holds nothing of the unit's and is left out; a strip holding its own title stays."""
    own = [_pic("p1-i1", (175, 74, 316, 161)), _pic("p1-i2", (62, 176, 429, 293))]
    ground = P("p1-d4", "drawing", (0, 76, 960, 540), {"fill": "#fdfdfd"})
    header = P("p1-d2", "drawing", (0, 0, 960, 77), {"fill": "#797b7c"})
    clip = (60.0, 72.0, 431.0, 295.0)
    assert cutouts._off_the_ground(clip, own + [ground, header], {"p1-i1", "p1-i2"}) == (60.0, 76, 431.0, 295.0)
    title = _txt("p1-t1", (100, 72, 200, 75.5), "Brands")
    assert cutouts._off_the_ground(clip, own + [ground, header, title], {"p1-i1", "p1-i2", "p1-t1"}) == clip


def test_an_icon_is_read_with_the_words_it_is_printed_beside_in_its_own_panel():
    """Two panels side by side. The labels put two icons at the end: the chart icon printed right of
    the left panel's first line, the rupee icon right of the right panel's heading. Each moves next
    to its words; an icon already next to its words stays."""
    pp = {1: [P("p1-d1", "drawing", (15, 91, 473, 512), {"fill": "#deebf7"}), P("p1-d2", "drawing", (495, 92, 947, 261), {"fill": "#e2f0d9"}),
              _txt("p1-t3", (28, 103, 400, 121), "Expected to be EPS accretive"), _txt("p1-t5", (28, 189, 359, 207), "Drive improvement"),
              _txt("p1-t12", (28, 446, 342, 464), "Additional capacity"), _txt("p1-t13", (506, 137, 859, 155), "Capital Allocation"),
              _pic("p1-i4", (415, 97, 459, 151)), _pic("p1-i3", (883, 172, 935, 224)), _pic("p1-i5", (406, 408, 463, 464))]}
    blocks = [_blk("s1b1", "paragraph", ["p1-t3"], role="paragraph"), _blk("s1b2", "heading", ["p1-t5"], level=3),
              _blk("s1b3", "list", ["p1-t12"]), _blk("s1b4", "image", ["p1-i5"], image_kind="icon"),
              _blk("s1b5", "heading", ["p1-t13"], level=3), _blk("s1b6", "image", ["p1-i3"], image_kind="icon"),
              _blk("s1b7", "image", ["p1-i4"], image_kind="icon")]
    doc = _doc(blocks, page=(960, 540))
    site_v2.place_icons(doc, pp)
    assert [b["id"] for b in doc["sections"][0]["blocks"]] == ["s1b1", "s1b7", "s1b2", "s1b3", "s1b4", "s1b5", "s1b6"]


def test_a_row_of_logos_printed_under_a_panel_of_boxes_is_its_own_unit_not_the_boxes_icons():
    """Four strength boxes on one white panel, each with its icon; the brands' logos printed in a row
    under the panel, reaching past it to the left. The labels gave the logos to the boxes: they are a
    row of their own. Icons set over each card of a row of cards stay the cards'."""
    panel = P("p1-d5", "drawing", (573, 88, 946, 446), {"fill": "#ffffff"})
    words = [_txt(f"p1-t{k}", (664, 110 + 95 * k, 880, 125 + 95 * k), f"Strength {k}") for k in range(4)]
    icons = [_pic(f"p1-i{k}", (592, 100 + 95 * k, 648, 150 + 95 * k)) for k in range(4)]
    logos = [_pic("p1-i11", (370, 472, 451, 538)), _pic("p1-i12", (444, 457, 613, 540)), _pic("p1-i13", (595, 469, 763, 535))]
    own = words + icons[:1] + logos
    page = [panel] + words + icons + logos
    assert {p.id for p in site_v2._row_outside_boxes(own, page)} == {"p1-i11", "p1-i12", "p1-i13"}
    assert site_v2._beside_row(_pic("p1-i14", (213, 480, 341, 533)), logos)
    # cards in a row, each icon over its card's box: no row of its own
    cards = [P(f"p1-d{k}", "drawing", (60 + 200 * k, 120, 220 + 200 * k, 200), {"fill": "#eeeeee"}) for k in range(3)]
    cwords = [_txt(f"p1-t{k}", (70 + 200 * k, 140, 210 + 200 * k, 155), f"Card {k}") for k in range(3)]
    cicons = [_pic(f"p1-i{k}", (110 + 200 * k, 60, 170 + 200 * k, 110)) for k in range(3)]
    assert site_v2._row_outside_boxes(cwords + cicons, cards + cwords + cicons) == []


def _wash_png(size=(145, 185), colour=(0, 51, 255), alpha=36) -> bytes:
    from PIL import Image
    im = Image.new("RGBA", size, colour + (alpha,))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_a_see_through_wash_under_another_blocks_list_is_its_ground_not_a_picture():
    b = {"id": "s1b9", "type": "image", "ids": ["p1-i7"], "source": {"page": 1, "bbox": [5, 299, 161, 498]}}
    im = {"bbox": [5, 299, 161, 498]}
    lines = [_txt(f"p1-t{k}", (12, 330 + 14 * k, 120, 342 + 14 * k), f"Variant {k}") for k in range(4)]
    pp = {1: [_pic("p1-i7", (5, 299, 161, 498))] + lines}
    assert site_v2.wash_picture(_wash_png())
    assert site_v2.band_under_words(b, im, pp, _wash_png())
    # with no words on it, a wash is left alone here
    assert not site_v2.band_under_words(b, im, {1: [_pic("p1-i7", (5, 299, 161, 498))]}, _wash_png())
    # a photo on white with words over it stays a photo: it is opaque, and full of detail
    from PIL import Image
    photo = Image.new("RGB", (150, 190), (250, 250, 250))
    for x in range(40, 110):
        for y in range(40, 150):
            photo.putpixel((x, y), ((x * 7) % 255, (y * 3) % 255, (x * y) % 255))
    buf = io.BytesIO()
    photo.save(buf, "PNG")
    assert not site_v2.wash_picture(buf.getvalue())
    assert not site_v2.band_under_words(b, im, pp, buf.getvalue())
    # and so does a cut-out picture whose drawn part is solid
    assert not site_v2.wash_picture(_wash_png(alpha=255))


def _bar_png(size=(400, 40), colour=(232, 236, 242)) -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle((2, 2, size[0] - 3, size[1] - 3), radius=8, fill=colour + (255,))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_a_pale_bar_under_a_subtitle_is_its_ground_and_a_product_photo_on_white_is_not():
    b = {"id": "s1b9", "type": "image", "ids": ["p1-i5"], "source": {"page": 1, "bbox": [65, 65, 778, 132]}}
    im = {"bbox": [65, 65, 778, 132]}
    pp = {1: [_pic("p1-i5", (65, 65, 778, 132)), _txt("p1-t3", (140, 72, 700, 95), "Soaps, Shower Gels"),
              _txt("p1-t4", (200, 100, 640, 123), "Skin Care, Shampoos")]}
    assert site_v2.light_card(_bar_png())
    assert site_v2.band_under_words(b, im, pp, _bar_png())
    # a product on white, words of a panel beside it reaching over its box: a photo still
    from PIL import Image, ImageDraw
    photo = Image.new("RGB", (160, 160), (250, 250, 250))
    d = ImageDraw.Draw(photo)
    for k in range(0, 60, 4):
        d.rectangle((30 + k, 40 + k // 2, 130 - k // 3, 120), outline=((k * 9) % 255, 120, (k * 5) % 255))
    buf = io.BytesIO()
    photo.save(buf, "PNG")
    assert not site_v2.light_card(buf.getvalue())


def test_a_footer_band_on_the_slides_ground_is_left_out_of_the_cut():
    """The footer band (removed with the page number on it) lies on the slide's light ground, whose
    box ends a hair short of the page corner: the band's own path goes from the cut's SVG all the
    same; the ground's stays."""
    ground = P("p1-d4", "drawing", (0, 76.38, 959.97, 540), {"fill": "#fdfdfd", "paths": 1})
    band = P("p1-d5", "drawing", (799.98, 521.4, 960, 540), {"fill": "#00153e", "paths": 1})
    clip = (0, 76.38, 916.7, 540)
    drop = cutouts.shape_dropper([ground], [band], clip)
    assert drop((799.98, 445.02, 960.04, 463.62))                     # the band's path
    assert not drop((0, 0, 959.97, 463.62))                           # the ground's
    assert not drop((900, 450, 910, 460))                             # a small shape on the ground, in the band's box
    # a shown shape with the band's own box keeps that path
    twin = P("p1-d9", "drawing", (799.98, 521.4, 960, 540), {"fill": "#ffffff", "paths": 1})
    assert not cutouts.shape_dropper([ground, twin], [band], clip)((799.98, 445.02, 960.04, 463.62))


def test_a_banded_panel_is_cut_under_its_heading_even_when_one_photo_was_read_before_it():
    """Two banded headings side by side. Under the right one, five photos; the labels read the first
    of them before its heading. The panel is one cut standing under its heading. Under the left one,
    two photos: a panel too (its band says so)."""
    pieces = [P("p1-d1", "drawing", (10, 90, 258, 112), {"fill": "#1f4e79"}), _txt("p1-t1", (30, 92, 240, 110), "Flavour-Led"),
              P("p1-d2", "drawing", (266, 90, 630, 112), {"fill": "#1f4e79"}), _txt("p1-t2", (300, 92, 600, 110), "Festive"),
              _pic("p1-i1", (10, 118, 258, 245)), _pic("p1-i2", (10, 250, 258, 385)),
              _pic("p1-i3", (267, 118, 387, 265)), _pic("p1-i4", (390, 118, 508, 265)), _pic("p1-i5", (511, 118, 630, 265)),
              _pic("p1-i6", (267, 268, 508, 385)), _pic("p1-i7", (511, 268, 630, 385))]
    blocks = [_blk("s1b1", "heading", ["p1-t1"], level=2), _blk("s1b2", "image", ["p1-i1"], image_kind="photo"),
              _blk("s1b3", "image", ["p1-i2"], image_kind="photo"), _blk("s1b4", "image", ["p1-i3"], image_kind="photo"),
              _blk("s1b5", "heading", ["p1-t2"], level=2)] + \
        [_blk(f"s1b{k}", "image", [f"p1-i{k - 2}"], image_kind="photo") for k in (6, 7, 8, 9)]
    units: dict = {}
    site_v2.plan_collages(_doc(blocks, page=(640, 400)), {1: pieces}, units, set())
    assert sorted(units) == ["s1b2", "s1b6"]
    assert blocks[3].get("taken_into") == "s1b6" and blocks[2].get("taken_into") == "s1b2"


def test_two_panel_titles_on_one_band_strip_head_a_panel_each():
    """Both panels' titles sit on one band shape across the slide: each heading's band is its own half
    of the strip, so each panel is cut under its own title, never one cut of both."""
    pieces = [P("p1-d4", "drawing", (15, 81, 943, 113), {"fill": "#0f4c5c"}),
              _txt("p1-t3", (82, 90, 318, 108), "Flavour-Led"), _txt("p1-t4", (537, 90, 805, 108), "Festive"),
              _pic("p1-i3", (15, 120, 386, 310)), _pic("p1-i2", (16, 317, 387, 521)), _pic("p1-i8", (400, 119, 579, 339)),
              _pic("p1-i6", (585, 119, 761, 339)), _pic("p1-i7", (767, 120, 943, 339)), _pic("p1-i4", (400, 345, 761, 521)),
              _pic("p1-i5", (768, 344, 944, 521))]
    blocks = [_blk("s1b1", "heading", ["p1-t3"], level=2)] + \
        [_blk(f"s1b{k}", "image", [i], image_kind="product_photo") for k, i in ((2, "p1-i3"), (3, "p1-i2"), (4, "p1-i8"))] + \
        [_blk("s1b5", "heading", ["p1-t4"], level=2)] + \
        [_blk(f"s1b{k}", "image", [i], image_kind="product_photo") for k, i in ((6, "p1-i6"), (7, "p1-i7"), (8, "p1-i4"), (9, "p1-i5"))]
    units: dict = {}
    site_v2.plan_collages(_doc(blocks, page=(960, 540)), {1: pieces}, units, set())
    assert sorted(units) == ["s1b2", "s1b6"]
    assert blocks[3].get("taken_into") == "s1b6" and blocks[2].get("taken_into") == "s1b2"


def test_a_banded_panel_opening_with_running_text_is_cut_under_those_words():
    """Under a banded heading, a line of running text and then brand rows of logos and packs split over
    several blocks; the labels gave the running text one brand's logo. The panel is cut whole under
    the text, the logo in it; the text stays words of its own."""
    pieces = [P("p1-d8", "drawing", (45, 117, 545, 136), {"fill": "#23569d"}), _txt("p1-t4", (55, 118, 166, 135), "Recent"),
              _txt("p1-t5", (46, 149, 540, 162), "ITC is growing its brands portfolio"),
              _pic("p1-i1", (80, 190, 260, 260)), _pic("p1-i2", (270, 190, 500, 260)),
              _pic("p1-i3", (80, 300, 260, 380)), _pic("p1-i4", (66, 400, 134, 420)), _pic("p1-i5", (150, 400, 500, 470))]
    blocks = [_blk("s1b1", "heading", ["p1-t4"], level=2),
              _blk("s1b2", "paragraph", ["p1-t5", "p1-i4"], role="paragraph", images=[{"id": "p1-i4", "file": "images/x4.png"}]),
              _blk("s1b3", "image", ["p1-i1", "p1-i2"], image_kind="other_image"),
              _blk("s1b4", "image", ["p1-i3"], image_kind="other_image"), _blk("s1b5", "image", ["p1-i5"], image_kind="other_image")]
    units: dict = {}
    site_v2.plan_collages(_doc(blocks, page=(595, 842)), {1: pieces}, units, set())
    assert sorted(units) == ["s1b3"]
    assert "p1-i4" in {p.id for p in units["s1b3"]["own"]} and blocks[1]["ids"] == ["p1-t5"] and blocks[1]["images"] == []
    assert not blocks[1].get("taken_into") and blocks[3].get("taken_into") == "s1b3"


def test_a_panels_caption_printed_under_its_cut_is_read_right_after_it():
    pp = {1: [_txt("p1-t1", (290, 290, 560, 305), "Increasing affluence"), _txt("p1-t2", (110, 490, 370, 505), "Rapidly urbanising"),
              _pic("p1-i1", (280, 110, 575, 280)), _pic("p1-i2", (100, 330, 360, 480))]}
    blocks = [_blk("s1b1", "table", ["p1-i1"]), _blk("s1b2", "chart", ["p1-i2"]),
              _blk("s1b3", "heading", ["p1-t1"], level=2), _blk("s1b4", "heading", ["p1-t2"], level=2)]
    doc = _doc(blocks, page=(960, 540))
    units = {"s1b1": {"own": [pp[1][2]]}, "s1b2": {"own": [pp[1][3]]}}
    site_v2.place_captions(doc, pp, units)
    assert [b["id"] for b in doc["sections"][0]["blocks"]] == ["s1b1", "s1b3", "s1b2", "s1b4"]


def test_a_heading_over_a_unit_and_a_source_line_under_a_heading_stay_where_they_are_read():
    pp = {1: [_txt("p1-t1", (280, 60, 560, 75), "Strengthening Relationships"), _pic("p1-i1", (290, 85, 560, 300)),
              _txt("p1-t2", (20, 330, 300, 337), "A Bouquet of Brands"), _txt("p1-t3", (20, 340, 200, 350), "(Source: Panel)"),
              _pic("p1-i2", (20, 200, 260, 328))]}
    blocks = [_blk("s1b1", "paragraph", [], role="paragraph"), _blk("s1b2", "heading", ["p1-t1"], level=2),
              _blk("s1b3", "diagram", ["p1-i1"]), _blk("s1b4", "chart", ["p1-i2"]), _blk("s1b5", "heading", ["p1-t2"], level=2),
              _blk("s1b6", "paragraph", ["p1-t3"], role="caption")]
    doc = _doc(blocks, page=(600, 400))
    order = [b["id"] for b in blocks]
    site_v2.place_captions(doc, pp, {"s1b3": {"own": [pp[1][1]]}, "s1b4": {"own": [pp[1][4]]}})
    assert [b["id"] for b in doc["sections"][0]["blocks"]] == order


def test_a_kpi_tiles_value_and_label_are_words_apart_in_the_pages_text():
    """"~45" and "External stakeholders" of one tile are two words on the page ("~45 External"), never
    one ("~45External"): the completeness check finds every word of the tile."""
    from app.render import site
    from app.v2 import build as bd
    tmpl = site._ENV.from_string('{% from "_document.html" import v2_kpis with context %}<article>{{ v2_kpis(b, figures) }}</article>')
    html = tmpl.render(b={"id": "s1b1", "tiles": [{"value": [{"t": "~45"}], "label": [{"t": "External stakeholders"}],
                                                   "change": [{"t": "up 3%"}]}]}, figures={})
    words = bd._words(bd.site_text({"x.html": html.encode()}))
    assert words[:5] == ["45", "external", "stakeholders", "up", "3"]


def test_goal_tiles_on_one_column_ground_are_cut_one_per_heading():
    """A column of three goal tiles on one pale ground, each read after its own heading and photo: three
    cuts, each standing under its heading, never one cut of the column under the first heading."""
    pieces = [P("p1-d4", "drawing", (990, 140, 1191, 755), {"fill": "#efe5e8"})]
    blocks = []
    for k in range(3):
        y = 150 + 205 * k
        b = 10 * k
        pieces += [_txt(f"p1-t{b + 1}", (656, y, 740, y + 30), f"Goal {k}"), _pic(f"p1-i{k + 1}", (645, y - 10, 986, y + 185)),
                   _txt(f"p1-t{b + 2}", (1001, y, 1092, y + 22), "Promote practices"),
                   _txt(f"p1-t{b + 3}", (1051, y + 70, 1135, y + 100), "4 million acres"),
                   _txt(f"p1-t{b + 4}", (1051, y + 110, 1135, y + 140), "3.19 million acres")]
        blocks += [_blk(f"s1b{b + 1}", "heading", [f"p1-t{b + 1}"], level=2),
                   _blk(f"s1b{b + 2}", "image", [f"p1-i{k + 1}"], image_kind="photo"),
                   _blk(f"s1b{b + 3}", "paragraph", [f"p1-t{b + 2}"], role="paragraph"),
                   _blk(f"s1b{b + 4}", "kpi_tiles", [f"p1-t{b + 3}", f"p1-t{b + 4}"])]
    units: dict = {}
    site_v2.plan_panels(_doc(blocks, page=(1191, 842)), {1: pieces}, units, set())
    assert sorted(units) == ["s1b13", "s1b23", "s1b3"]
    assert {b["id"]: b.get("taken_into") for b in blocks if b.get("taken_into")} == {"s1b4": "s1b3", "s1b14": "s1b13", "s1b24": "s1b23"}
    # (the column's ground is no unit's own: each cut clips it as the backdrop of its words)
    assert all("p1-d4" not in {p.id for p in u["own"]} for u in units.values())


def test_an_infographic_whose_headings_sit_on_its_panels_stays_one_panel():
    """Tiles under "Economic" and "Social", both headings printed on the panels' own ground: one
    infographic, one cut, as before."""
    pieces = [P("p1-d1", "drawing", (20, 50, 560, 400), {"fill": "#3f4aa0"}),
              _txt("p1-t1", (30, 55, 120, 70), "Economic"), _txt("p1-t2", (30, 80, 200, 110), "808.67 billion"),
              _txt("p1-t3", (300, 55, 380, 70), "Social"), _txt("p1-t4", (300, 80, 480, 110), "82 Employee Index")]
    blocks = [_blk("s1b1", "heading", ["p1-t1"], level=2), _blk("s1b2", "kpi_tiles", ["p1-t2"]),
              _blk("s1b3", "heading", ["p1-t3"], level=2), _blk("s1b4", "kpi_tiles", ["p1-t4"])]
    units: dict = {}
    site_v2.plan_panels(_doc(blocks, page=(1191, 842)), {1: pieces}, units, set())
    assert sorted(units) == ["s1b1"] and blocks[3].get("taken_into") == "s1b1"


def test_a_photo_in_its_frame_takes_one_place_in_a_row_of_photos():
    # four dishes in rings, the third labelled with its ring: it stands in the row with the others
    framed = site_v2.picture_group([{"file": "ring.png", "bbox": [487, 310, 701, 524]},
                                    {"file": "dish.jpeg", "bbox": [511, 334, 673, 497]}])
    assert site_v2.group_share(framed, 960) is None
    # a strip of logos side by side still takes its row, at its printed share
    strip = site_v2.picture_group([{"file": "a.png", "bbox": [63, 554, 300, 600]}, {"file": "b.png", "bbox": [300, 554, 529, 600]}])
    assert site_v2.group_share(strip, 595.28) is not None


def test_pale_words_on_a_pale_panel_are_its_lettering_cut_as_printed():
    """Words printed faded into a plain panel ("aluminium upstream …" behind a panel's title) are the
    backdrop's lettering: their list is cut as printed, never set as bullets. Dark words stay text."""
    pdf = pymupdf.open()
    page = pdf.new_page(width=600, height=400)
    page.draw_rect(pymupdf.Rect(0, 60, 250, 380), color=None, fill=(0.875, 0.914, 0.937))
    pale, dark = (0.741, 0.843, 0.933), (0.1, 0.1, 0.1)
    for k, w in enumerate(("aluminium", "upstream", "copper")):
        page.insert_text((30, 120 + 34 * k), w, fontsize=30, color=pale)
    page.insert_text((30, 300), "Novelis shipments", fontsize=14, color=dark)
    data = pdf.tobytes()
    words = [P(f"p1-t{k + 1}", "text", (30, 96 + 34 * k, 200, 126 + 34 * k), {"text": w, "colour": "#bdd7ee"})
             for k, w in enumerate(("aluminium", "upstream", "copper"))]
    note = P("p1-t9", "text", (30, 288, 160, 304), {"text": "Novelis shipments", "colour": "#1a1a1a"})
    doc = _doc([_blk("s1b1", "list", [w.id for w in words]), _blk("s1b2", "paragraph", ["p1-t9"], role="paragraph")], page=(600, 400))
    units: dict = {}
    site_v2.faded_blocks(doc, {1: words + [note]}, data, units)
    assert sorted(units) == ["s1b1"] and {p.id for p in units["s1b1"]["own"]} == {w.id for w in words}
