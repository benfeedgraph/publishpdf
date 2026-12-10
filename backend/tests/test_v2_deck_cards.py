"""Slide pages of groups set side by side (a deck's business portfolio, a grid of products, boxes of
brand logos) show as the PDF lays them out: each group one card, in the PDF's order and rows, every
photo with its own caption, none dropped, no heading left empty."""

from __future__ import annotations

from app.render import cutouts, site, site_v2
from app.v2 import label as lb

P = cutouts.Piece
W, H = 960.0, 540.0


def _doc(blocks: list[dict], drawings=()) -> dict:
    return {"pages": [{"page": 1, "width": W, "height": H, "title_ids": ["p1-t1"], "header_footer_ids": []}],
            "metadata": {}, "figures": {},
            "sections": [{"id": "s1", "heading": [{"t": "Portfolio"}], "heading_ids": ["p1-t1"], "blocks": blocks}]}


def _blk(bid, typ, ids, **kw):
    return {"id": bid, "type": typ, "ids": ids, "source": {"page": 1, "bbox": [0, 0, 1, 1]}, **kw}


def _txt(pid, box, text="Words"):
    return P(pid, "text", box, {"text": text})


def _pic(pid, box, f=None):
    return P(pid, "image", box, {"xref": 1, "file": f or f"images/{pid}.png"})


def _head(bid, pid, text, level=2):
    return _blk(bid, "heading", [pid], runs=[{"t": text}], level=level)


def _img(bid, pics, caption=None, kind="photo"):
    return _blk(bid, "image", [p.id for p in pics], image_kind=kind, caption=caption or [],
                images=[{"id": p.id, "file": p.data["file"], "bbox": list(p.bbox)} for p in pics])


def _plan(doc, pieces):
    """The renderer's reading plan for the page (card_groups before normalise, plan_cards after)."""
    pp = {1: pieces}
    units = site_v2.plan_units(doc, pp)
    site_v2.card_groups(doc, pp, units)
    doc = site_v2.normalise(doc)
    for s in doc["sections"]:
        site_v2._rows(s)
        site_v2.plan_cards(s)
    return doc


def _ids(it) -> list[str]:
    return [b["id"] for b in site_v2._item_blocks(it)]


def _html(s) -> str:
    t = site._ENV.from_string('{% from "_document.html" import v2_section with context %}{{ v2_section(s, figures) }}')
    return t.render(s=s, figures={}, base_path="/")


# ------------------------------------------------------------------ a photo printed again at other sizes

def test_a_photo_printed_again_at_other_sizes_is_no_running_picture():
    # a business's photo on the overview page, in a column of the strategy page and full size on its
    # own page is that page's content each time; a corner logo printed alike on every page is furniture
    def page(n, f, box):
        return {"id": f"s{n}b1", "type": "image", "source": {"page": n}, "images": [{"file": f, "bbox": list(box)}]}
    doc = {"sections": [{"blocks": [
        page(1, "images/photo.jpeg", (620, 399, 843, 505)), page(2, "images/photo.jpeg", (40, 300, 300, 420)),
        page(3, "images/photo.jpeg", (0, 60, 960, 540)),
        page(1, "images/logo.png", (885, 22, 953, 78)), page(2, "images/logo.png", (885, 22, 953, 78)),
        page(3, "images/logo.png", (885.5, 22, 953.5, 78))]}]}
    assert site_v2.running_pictures(doc) == {"images/logo.png"}


# ------------------------------------------------------------------ a grid of captioned products

def _T(k, text, box):
    return {"id": f"p12-t{k}", "text": text, "bbox": box, "size": 10, "bold": False, "italic": False, "colour": "#000000", "font": "F"}


def _I(k, box):
    return {"id": f"p12-i{k}", "bbox": box, "xref": 100 + k, "pixels": [9, 9], "format": "png", "name": f"{k}.png"}


def test_a_grid_of_captioned_products_pairs_each_shot_with_the_caption_printed_under_it():
    # two rows of three products, each named under its shot; the labels put two captions in one block,
    # gave one product's two shots to its neighbour and left a shot in the page's decoration
    page = {"page": 12, "width": W, "height": H, "drawings": [],
            "text": [_T(1, "Dark Fantasy", [60, 230, 200, 244]), _T(2, "YiPPee!", [330, 230, 430, 244]),
                     _T(3, "Wonderz", [620, 230, 720, 244]),
                     _T(4, "Savlon", [60, 470, 200, 484]), _T(5, "Nimwash", [330, 470, 430, 484]),
                     _T(6, "Engage", [620, 470, 720, 484])],
            "images": [_I(1, [50, 100, 120, 220]), _I(2, [130, 100, 210, 220]), _I(3, [320, 110, 440, 220]),
                       _I(4, [610, 100, 730, 220]), _I(5, [50, 340, 210, 460]), _I(6, [320, 340, 440, 460]),
                       _I(7, [610, 340, 730, 460])]}
    im = lambda ids, caps: {"type": "image", "image_kind": "product_photo", "ids": [f"p12-i{k}" for k in ids],  # noqa: E731
                            "caption_ids": [f"p12-t{c}" for c in caps]}
    labelled = {"page": 12, "title_ids": [], "blocks": [
        im([1], [1, 2]), im([2, 3], []), im([4], [3]), im([5], [4]), im([6], [5]), im([], [6]),
        {"type": "decoration", "ids": ["p12-i7"]}]}
    assert lb.caption_grid(page, labelled) > 0
    got = [(b["ids"], b["caption_ids"]) for b in labelled["blocks"] if b["type"] == "image"]
    assert got == [(["p12-i1", "p12-i2"], ["p12-t1"]), (["p12-i3"], ["p12-t2"]), (["p12-i4"], ["p12-t3"]),
                   (["p12-i5"], ["p12-t4"]), (["p12-i6"], ["p12-t5"]), (["p12-i7"], ["p12-t6"])]
    assert all(b["type"] != "decoration" for b in labelled["blocks"])          # (its one picture is a shot now)
    # (done once: again, nothing changes)
    assert lb.caption_grid(page, labelled) == 0


def test_a_column_of_captions_is_no_grid():
    page = {"page": 12, "width": W, "height": H, "drawings": [],
            "text": [_T(1, "One", [60, 130, 200, 144]), _T(2, "Two", [60, 250, 200, 264]), _T(3, "Three", [60, 370, 200, 384])],
            "images": [_I(1, [60, 40, 200, 125]), _I(2, [60, 160, 200, 245]), _I(3, [60, 280, 200, 365])]}
    labelled = {"page": 12, "title_ids": [], "blocks": [
        {"type": "image", "ids": ["p12-i1", "p12-i2"], "caption_ids": ["p12-t1"]},
        {"type": "image", "ids": ["p12-i3"], "caption_ids": ["p12-t2", "p12-t3"]}]}
    assert lb.caption_grid(page, labelled) == 0


# ------------------------------------------------------------------ heading groups set side by side

def _portfolio():
    """Three businesses side by side, each a heading over its photo; a source line under the row."""
    pieces = [_txt("p1-t1", (40, 20, 600, 50), "Portfolio"),
              _txt("p1-t2", (100, 100, 200, 116), "Hotels"), _txt("p1-t3", (420, 100, 540, 116), "Paperboards"),
              _txt("p1-t4", (740, 100, 840, 116), "Agri Business"),
              _pic("p1-i1", (40, 130, 300, 300)), _pic("p1-i2", (340, 130, 600, 300)), _pic("p1-i3", (660, 130, 920, 300)),
              _txt("p1-t5", (40, 480, 920, 494), "Source: company data for the year")]
    on = {p.id: p for p in pieces}
    blocks = [_head("s1b1", "p1-t2", "Hotels"), _img("s1b2", [on["p1-i1"]]),
              _head("s1b3", "p1-t3", "Paperboards"), _img("s1b4", [on["p1-i2"]]),
              _head("s1b5", "p1-t4", "Agri Business"), _img("s1b6", [on["p1-i3"]]),
              _blk("s1b7", "paragraph", ["p1-t5"], runs=[{"t": "Source: company data for the year"}])]
    return pieces, blocks


def test_groups_set_side_by_side_are_one_card_each_in_one_row_as_printed():
    pieces, blocks = _portfolio()
    doc = _plan(_doc(blocks), pieces)
    plan = doc["sections"][0]["plan"]
    cards = [it for it in plan if it.get("cards")]
    assert len(cards) == 1
    assert [[_ids(x) for x in c["items"]] for c in cards[0]["cards"]] == [
        [["s1b1"], ["s1b2"]], [["s1b3"], ["s1b4"]], [["s1b5"], ["s1b6"]]]
    assert [c["w"] for c in cards[0]["cards"]] == [260.0, 260.0, 260.0]
    # (the source line under the whole row is the page's, read after the cards)
    assert _ids(plan[-1]) == ["s1b7"] and plan.index(cards[0]) == len(plan) - 2
    html = _html(doc["sections"][0])
    assert html.count('class="v2-cards"') == 1 and html.count('<div class="v2-card"') == 3
    assert html.index('id="s1b1"') < html.index('id="s1b2"') < html.index('id="s1b3"') < html.index('id="s1b6"') < html.index("Source:")
    # (the markdown edition reads them in the same order)
    md = site_v2.render_markdown_v2({**doc, "metadata": {"company": "C", "title": "T"}}, "/r/")
    assert md.index("Hotels") < md.index("Paperboards") < md.index("Agri Business") < md.index("Source:")


def test_groups_set_one_under_another_are_no_cards():
    pieces = [_txt("p1-t1", (40, 20, 600, 50), "Portfolio"), _txt("p1-t2", (100, 100, 200, 116), "Hotels"),
              _pic("p1-i1", (40, 130, 300, 250)), _txt("p1-t3", (100, 280, 200, 296), "Paperboards"),
              _pic("p1-i2", (40, 310, 300, 430))]
    on = {p.id: p for p in pieces}
    blocks = [_head("s1b1", "p1-t2", "Hotels"), _img("s1b2", [on["p1-i1"]]),
              _head("s1b3", "p1-t3", "Paperboards"), _img("s1b4", [on["p1-i2"]])]
    doc = _plan(_doc(blocks), pieces)
    assert not any(it.get("cards") for it in doc["sections"][0]["plan"])


def test_a_shared_note_read_between_columns_follows_the_printed_row():
    pieces, blocks = _portfolio()
    # The reading puts the note after the second photo, even though it lies below all three cards.
    blocks.insert(4, blocks.pop())
    plan = _plan(_doc(blocks), pieces)["sections"][0]["plan"]
    assert len(plan[0]["cards"]) == 3
    assert _ids(plan[-1]) == ["s1b7"]


# ------------------------------------------------------------------ a portfolio slide: groups of groups

def _fmcg():
    """Four FMCG businesses in a band between two rules, its name on a pill in their middle (read among
    them, no blocks of its own); three more businesses in a row under the band."""
    t = lambda k, box, text: _txt(f"p1-t{k}", box, text)  # noqa: E731
    i = lambda k, box: _pic(f"p1-i{k}", box)  # noqa: E731
    pieces = [t(1, (40, 20, 600, 50), "Portfolio"),
              P("p1-d9", "drawing", (60, 85, 900, 350), {"stroke": "#800080"}),
              P("p1-d1", "drawing", (420, 252, 516, 282), {"fill": "#e6e0ec"}),
              t(2, (236, 94, 276, 110), "Foods"), i(1, (78, 118, 300, 237)), i(2, (310, 118, 480, 260)),
              t(3, (630, 90, 721, 106), "Personal Care"), i(3, (494, 110, 800, 233)), i(4, (700, 180, 820, 250)),
              t(4, (188, 246, 341, 262), "Education"), i(5, (142, 264, 384, 340)),
              t(10, (450, 260, 490, 276), "FMCG"),
              t(5, (577, 252, 789, 268), "Safety Matches"), i(7, (555, 270, 822, 343)),
              t(6, (198, 367, 240, 383), "Hotels"), i(8, (117, 397, 340, 500)),
              t(7, (367, 365, 582, 381), "Paperboards"), i(9, (366, 399, 589, 506)),
              t(8, (668, 365, 756, 381), "Agri Business"), i(10, (620, 399, 843, 505))]
    on = {p.id: p for p in pieces}
    pics = lambda *ks: [on[f"p1-i{k}"] for k in ks]  # noqa: E731
    blocks = [_head("s1b1", "p1-t2", "Foods"), _img("s1b2", pics(1, 2), kind="product_photo"),
              _head("s1b3", "p1-t3", "Personal Care"), _img("s1b4", pics(3, 4), kind="product_photo"),
              _head("s1b5", "p1-t4", "Education"), _img("s1b6", pics(5), kind="product_photo"),
              _head("s1b7", "p1-t10", "FMCG"),
              _head("s1b8", "p1-t5", "Safety Matches"), _img("s1b10", pics(7), kind="product_photo"),
              _head("s1b11", "p1-t6", "Hotels"), _img("s1b12", pics(8)),
              _head("s1b13", "p1-t7", "Paperboards"), _img("s1b14", pics(9)),
              _head("s1b15", "p1-t8", "Agri Business"), _img("s1b16", pics(10))]
    return pieces, blocks


def test_a_heading_with_no_blocks_in_a_frame_round_cards_names_them():
    pieces, blocks = _fmcg()
    doc = _plan(_doc(blocks), pieces)
    plan = doc["sections"][0]["plan"]
    # FMCG is read first and heads its four businesses (one level down), two rows of two as printed;
    # the three businesses under the band are a row of their own
    assert _ids(plan[0]) == ["s1b7"] and plan[0]["b"]["level"] == 2
    rows = [[[x for it in c["items"] for x in _ids(it)] for c in it["cards"]] for it in plan[1:]]
    assert rows == [[["s1b1", "s1b2"], ["s1b3", "s1b4"]], [["s1b5", "s1b6"], ["s1b8", "s1b10"]],
                    [["s1b11", "s1b12"], ["s1b13", "s1b14"], ["s1b15", "s1b16"]]]
    levels = {b["id"]: b["level"] for s in doc["sections"] for b in s["blocks"] if b["type"] == "heading"}
    assert [levels[k] for k in ("s1b1", "s1b3", "s1b5", "s1b8", "s1b11")] == [3, 3, 3, 3, 2]
    html = _html(doc["sections"][0])
    assert html.index(">FMCG<") < html.index(">Foods<") and html.count('<div class="v2-card"') == 7


def _columns():
    """Three businesses side by side: Fresh Food (its list, then its photos); ITC Infotech, its photo
    printed just above its heading but set aside by the labels (in no block); ITC Hotels, whose photo
    under its list the reading put before its heading, in Infotech's part."""
    t = lambda k, box, text: _txt(f"p1-t{k}", box, text)  # noqa: E731
    pieces = [t(1, (40, 20, 600, 50), "Portfolio"),
              t(2, (45, 300, 183, 313), "Fresh Food"), t(3, (45, 320, 195, 380), "Four brands and kitchens"),
              _pic("p1-i3", (45, 390, 195, 490)),
              _pic("p1-i1", (207, 283, 388, 405)), t(4, (211, 410, 336, 423), "ITC Infotech"),
              t(5, (211, 430, 368, 480), "Global technology solutions"),
              t(6, (388, 300, 513, 313), "ITC Hotels"), t(7, (388, 320, 560, 370), "Iconic properties"),
              _pic("p1-i2", (388, 385, 545, 490))]
    on = {p.id: p for p in pieces}
    para = lambda bid, pid: _blk(bid, "paragraph", [pid], runs=[{"t": on[pid].data["text"]}])  # noqa: E731
    blocks = [_head("s1b1", "p1-t2", "Fresh Food"), para("s1b2", "p1-t3"), _img("s1b3", [on["p1-i3"]]),
              _head("s1b4", "p1-t4", "ITC Infotech"), para("s1b5", "p1-t5"), _img("s1b6", [on["p1-i2"]]),
              _head("s1b7", "p1-t6", "ITC Hotels"), para("s1b8", "p1-t7")]
    return pieces, blocks


def test_a_cards_photos_stay_in_it_one_set_aside_and_one_read_before_the_next_heading():
    pieces, blocks = _columns()
    doc = _plan(_doc(blocks), pieces)
    plan = doc["sections"][0]["plan"]
    assert len(plan) == 1 and plan[0].get("cards")
    cards = [[x for it in c["items"] for x in _ids(it)] for c in plan[0]["cards"]]
    # each card top down as printed: Infotech's photo over its heading, Hotels' photo under its list
    assert cards == [["s1b1", "s1b2", "s1b3"], ["s1b4p", "s1b4", "s1b5"], ["s1b7", "s1b8", "s1b6"]]
    photo = next(b for s in doc["sections"] for b in s["blocks"] if b["id"] == "s1b4p")
    assert [f["key"] for f in photo["files"]] == ["images/p1-i1.png"]


def test_a_later_sections_photo_stays_with_its_heading_under_a_row_of_cards():
    pieces, blocks = _portfolio()
    pieces += [_txt("p1-t6", (40, 370, 160, 388), "Field trials"),
               _pic("p1-i4", (370, 400, 590, 470))]
    blocks[-1:-1] = [_head("s1b8", "p1-t6", "Field trials"), _img("s1b9", [pieces[-1]])]
    doc = _plan(_doc(blocks), pieces)
    plan = doc["sections"][0]["plan"]
    ordered = [bid for it in plan for bid in _ids(it)]
    assert ordered.index("s1b8") < ordered.index("s1b9")
    assert not any("s1b9" in _ids(it) for it in plan if it.get("cards"))


def test_a_panels_background_covering_its_own_heading_stays_in_that_panel():
    pieces, blocks = _portfolio()
    pieces += [_txt("p1-t6", (345, 370, 410, 388), "Field trials"),
               _pic("p1-i4", (390, 350, 590, 470))]
    blocks[-1:-1] = [_head("s1b8", "p1-t6", "Field trials"), _img("s1b9", [pieces[-1]])]
    plan = _plan(_doc(blocks), pieces)["sections"][0]["plan"]
    ordered = [bid for it in plan for bid in _ids(it)]
    assert ordered.index("s1b8") < ordered.index("s1b9")


def test_a_left_aligned_page_footnote_follows_the_whole_row():
    pieces, blocks = _portfolio()
    pieces[-1] = _txt("p1-t5", (98, 515, 181, 532), "A page footnote")
    blocks[-1]["role"] = "footnote"
    plan = _plan(_doc(blocks), pieces)["sections"][0]["plan"]
    assert _ids(plan[-1]) == ["s1b7"]
    assert len(plan[0]["cards"]) == 3


# ------------------------------------------------------------------ a grid of products, each over its name

def _products(gutter: float = 30.0):
    """Two rows of products, each over its caption (one block each): three, then two."""
    pieces = [_txt("p1-t1", (40, 20, 600, 50), "Innovations")]
    blocks = []
    x = 60.0
    for k, (row, y) in enumerate([(0, 100), (0, 100), (0, 100), (1, 300), (1, 300)]):
        if k == 3:
            x = 60.0
        pic = _pic(f"p1-i{k + 1}", (x, y, x + 150, y + 120))
        cap = _txt(f"p1-t{k + 2}", (x + 10, y + 125, x + 140, y + 139), f"Product {k + 1}")
        pieces += [pic, cap]
        b = _img(f"s1b{k + 1}", [pic], caption=[{"t": f"Product {k + 1}"}], kind="product_photo")
        b["ids"].append(cap.id)
        blocks.append(b)
        x += 150 + gutter
    return pieces, blocks


def test_pictures_each_over_its_caption_set_side_by_side_are_a_row_of_figure_cards():
    pieces, blocks = _products()
    doc = _plan(_doc(blocks), pieces)
    plan = doc["sections"][0]["plan"]
    assert [[_ids(c["items"][0]) for c in it["cards"]] for it in plan] == [[["s1b1"], ["s1b2"], ["s1b3"]], [["s1b4"], ["s1b5"]]]
    assert all(c["figure"] and c["w"] == 150.0 for it in plan for c in it["cards"])
    html = _html(doc["sections"][0])
    assert html.count('class="v2-card v2-card-fig"') == 5 and html.count("<figcaption>") == 5


def test_a_grid_of_pictures_each_with_its_caption_is_no_collage_cut():
    # set edge to edge (a narrow gutter: one picture grid), each named under it: cards, not one cut
    pieces, blocks = _products(gutter=4.0)
    units = site_v2.plan_units(_doc(blocks), {1: pieces})
    assert units == {}


# ------------------------------------------------------------------ boxes of logos

def test_a_frame_drawn_round_a_group_of_logos_is_cut_whole_with_its_frame():
    pieces = [_txt("p1-t1", (40, 20, 600, 50), "Brands"),
              P("p1-d1", "drawing", (58, 71, 548, 500), {"stroke": "#385d8a"}),
              P("p1-d2", "drawing", (556, 90, 854, 500), {"stroke": "#385d8a"})]
    logos = [(100, 100, 250, 160), (300, 100, 450, 160), (100, 220, 250, 280), (300, 220, 450, 280), (100, 400, 180, 440),
             (190, 400, 260, 440), (600, 120, 700, 160), (720, 120, 820, 160), (600, 300, 700, 340), (720, 300, 820, 340)]
    pics = [_pic(f"p1-i{k + 1}", b) for k, b in enumerate(logos)]
    pieces += pics
    blocks = [_img("s1b1", pics[0:2], kind="logo"), _img("s1b2", pics[2:4], kind="logo"), _img("s1b3", pics[4:6], kind="logo"),
              _img("s1b4", pics[6:8], kind="logo"), _img("s1b5", pics[8:10], kind="logo")]
    units = site_v2.plan_units(_doc(blocks), {1: pieces})
    assert sorted(units) == ["s1b1", "s1b4"]
    assert units["s1b1"]["region"] == units["s1b4"]["region"] == "frame"
    assert units["s1b1"]["collage"] == ["s1b1", "s1b2", "s1b3"] and units["s1b4"]["collage"] == ["s1b4", "s1b5"]
    assert "p1-d1" in {p.id for p in units["s1b1"]["own"]} and "p1-d2" in {p.id for p in units["s1b4"]["own"]}


# ------------------------------------------------------------------ a picture the page clips away

def test_a_picture_the_page_clips_away_is_shown_nowhere():
    # a frame (a form) holding two packs side by side, a little wider than the first: the second is
    # placed on the page but all of it bar a sliver is clipped away
    import pymupdf
    art = pymupdf.open()
    ap = art.new_page(width=200, height=100)
    for x, colour in ((0, (200, 30, 60)), (95, (30, 60, 200))):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
        pix.set_rect(pix.irect, colour)
        ap.insert_image(pymupdf.Rect(x, 0, x + 100, 100), pixmap=pix)
    pdf = pymupdf.open()
    page = pdf.new_page(width=W, height=H)
    page.show_pdf_page(pymupdf.Rect(300, 200, 397, 300), art, 0, clip=pymupdf.Rect(0, 0, 97, 100))
    data = pdf.tobytes()
    with pymupdf.open(stream=data, filetype="pdf") as d:
        infos = d[0].get_image_info(xrefs=True)
    pics = [_pic(f"p1-i{k + 1}", tuple(i["bbox"])) for k, i in enumerate(sorted(infos, key=lambda i: i["bbox"][0]))]
    for p, i in zip(pics, sorted(infos, key=lambda i: i["bbox"][0])):
        p.data["xref"] = i["xref"]
    assert len(pics) == 2 and pics[1].bbox[2] >= 490        # (placed reaching far past the frame)
    doc = _doc([_img("s1b1", pics, kind="product_photo"), _img("s1b2", pics[1:], kind="product_photo")])
    assert site_v2.unseen_pictures(doc, {1: pics}, data) == ["p1-i2", "p1-i2"]
    blocks = doc["sections"][0]["blocks"]
    assert [b["id"] for b in blocks] == ["s1b1"] and blocks[0]["ids"] == ["p1-i1"]
    assert site_v2.picture_seen(data, 1, pics[0]) and not site_v2.picture_seen(data, 1, pics[1])


def test_a_faint_reflection_is_visible_where_its_own_ink_was_printed():
    import io

    import pymupdf
    from PIL import Image

    reflection = Image.new("RGBA", (100, 100), (220, 220, 220, 0))
    reflection.paste((220, 220, 220, 90), (0, 0, 100, 20))
    image = io.BytesIO()
    reflection.save(image, format="PNG")
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=360, height=140)
        first = pymupdf.Rect(10, 10, 110, 110)
        second = pymupdf.Rect(130, 10, 230, 110)
        third = pymupdf.Rect(250, 10, 350, 110)
        xref = page.insert_image(first, stream=image.getvalue())
        page.insert_image(second, xref=xref)
        page.draw_rect(second, color=None, fill=(1, 1, 1))
        page.insert_image(third, xref=xref)
        page.draw_rect((253, 10, 350, 110), color=None, fill=(1, 1, 1))
        data = pdf.tobytes()
    visible = _pic("p1-i1", tuple(first))
    hidden = _pic("p1-i2", tuple(second))
    edge = _pic("p1-i3", tuple(third))
    visible.data["xref"] = hidden.data["xref"] = edge.data["xref"] = xref
    assert site_v2.picture_seen(data, 1, visible)
    assert not site_v2.picture_seen(data, 1, hidden)
    assert not site_v2.picture_seen(data, 1, edge)


def test_a_closing_caption_below_framed_cards_stays_last():
    pieces, blocks = _portfolio()
    pieces.extend([P("p1-d9", "drawing", (0, 0, W, H), {}),
                   _txt("p1-t8", (360, 495, 610, 515), "Hotels that define the destinations")])
    blocks.append(_head("end", "p1-t8", "Hotels that define the destinations"))
    section = _plan(_doc(blocks), pieces)["sections"][0]
    assert _ids(section["plan"][-1]) == ["end"]
    assert any(item.get("cards") for item in section["plan"])


def test_a_divider_after_one_row_names_only_the_rows_below_it():
    pieces = [_txt("p1-t1", (30, 5, 150, 25), "Portfolio"),
              P("p1-d9", "drawing", (0, 0, W, H), {}),
              _txt("p1-t2", (100, 60, 220, 80), "Opening context"),
              _txt("p1-t3", (60, 200, 260, 220), "Outcomes"),
              _txt("p1-t4", (100, 270, 220, 290), "Climate"),
              _txt("p1-t5", (550, 270, 690, 290), "Livelihoods")]
    art = [_pic("p1-i1", (60, 90, 260, 170)), _pic("p1-i2", (50, 305, 260, 440)),
           _pic("p1-i3", (510, 305, 720, 440))]
    blocks = [_head("opening", "p1-t2", "Opening context"), _img("intro", art[:1]),
              _head("outcomes", "p1-t3", "Outcomes"), _head("climate", "p1-t4", "Climate"),
              _img("trees", art[1:2]), _head("livelihood", "p1-t5", "Livelihoods"), _img("farms", art[2:])]
    section = _plan(_doc(blocks), pieces + art)["sections"][0]
    order = [b["id"] for b in section["blocks"]]
    assert order.index("opening") < order.index("outcomes") < order.index("climate")
    assert len(next(item["cards"] for item in section["plan"] if item.get("cards"))) == 2


def test_two_headings_without_their_own_art_do_not_split_a_following_picture():
    left = _txt("p1-t2", (310, 210, 414, 225), "Human Capital")
    right = _txt("p1-t3", (430, 207, 542, 228), "Community Health")
    photo = _pic("p1-i1", (399, 242, 571, 356))
    blocks = [_head("capital", left.id, "Human Capital"), _head("health", right.id, "Community Health"),
              _img("healthcare", [photo])]
    section = _plan(_doc(blocks), [left, right, photo])["sections"][0]
    assert not any(item.get("cards") for item in section["plan"])
    assert [b["id"] for b in section["blocks"]] == ["capital", "health", "healthcare"]


def test_a_picture_panel_with_its_own_printed_heading_occupies_its_own_column():
    pieces, blocks = _portfolio()
    doc = _doc(blocks)
    label, panel = blocks[4:6]
    label["taken_into"] = panel["id"]
    on = {p.id: p for p in pieces}
    own = [on[label["ids"][0]], on[panel["ids"][0]]]
    site_v2.card_groups(doc, {1: pieces}, {panel["id"]: {"own": own}})
    leads = [b for b in blocks if b.get("_card")]
    assert [b["id"] for b in leads] == ["s1b1", "s1b3", "s1b6"]
    assert all(b["_card"]["row"] == leads[0]["_card"]["row"] for b in leads)
    assert [b["_card"]["order"] for b in leads] == [["s1b1", "s1b2"], ["s1b3", "s1b4"], ["s1b6"]]


def test_adjacent_cuts_stay_separate_when_one_starts_an_independent_card():
    def cut(bid, x):
        return {"id": bid, "cutout": {"page": 1, "bbox": f"{x},20,{x + 80},90", "max": 120}}
    left, right = cut("left", 10), cut("right", 110)
    right["_card"] = {"row": 1, "w": 80, "order": ["right"]}
    section = {"plan": [{"b": left}, {"b": right}]}
    site_v2._rows(section)
    assert [item["b"]["id"] for item in section["plan"]] == ["left", "right"]
    assert not any(item.get("row") for item in section["plan"])


def test_a_gallery_picture_group_uses_the_width_of_the_card_it_is_inside():
    pics = [{"file": "/left.png", "bbox": [0, 0, 90, 45]},
            {"file": "/right.png", "bbox": [100, 0, 190, 45]}]
    item = {"gallery": [{"files": pics, "page_w": 1000, "id": "photos", "image_kind": "photo"}]}
    section = {"plan": [{"cards": [{"w": 200, "items": [item]}]}]}
    assert "width:95.0%" in _html(section)
    assert "width:19.0%" in _html({"plan": [item]})


def test_a_subsection_heading_below_an_earlier_heading_stays_below_its_composite_art():
    # The first panel's illustration spans the height of the slide. Its heading and the later
    # divider remain in the same printed column, and the divider names the two subsections below.
    pieces = [_txt("p1-t1", (30, 5, 150, 25), "Portfolio"),
              P("p1-d9", "drawing", (0, 0, W, H), {}),
              _txt("p1-t2", (100, 60, 220, 80), "Industry recovery"),
              _txt("p1-t3", (100, 270, 240, 290), "Favourable conditions"),
              _txt("p1-t4", (100, 310, 220, 330), "Income"),
              _txt("p1-t5", (100, 420, 220, 440), "Urbanisation")]
    art = [_pic("p1-i1", (40, 90, 920, 500)), _pic("p1-i2", (60, 345, 260, 390)),
           _pic("p1-i3", (60, 450, 260, 490))]
    blocks = [_head("recovery", "p1-t2", "Industry recovery"), _img("composite", art[:1]),
              _head("conditions", "p1-t3", "Favourable conditions"),
              _head("income", "p1-t4", "Income"), _img("jobs", art[1:2]),
              _head("urban", "p1-t5", "Urbanisation"), _img("towns", art[2:])]
    section = _plan(_doc(blocks), pieces + art)["sections"][0]
    order = [b["id"] for b in section["blocks"]]
    assert order.index("recovery") < order.index("conditions") < order.index("income")
    assert next(b for b in section["blocks"] if b["id"] == "recovery")["level"] == 2


def test_shared_note_read_before_its_columns_contents_follows_the_cards():
    pieces, blocks = _portfolio()
    blocks.insert(3, blocks.pop())
    plan = _plan(_doc(blocks), pieces)["sections"][0]["plan"]
    assert [[_ids(it) for it in c["items"]] for c in plan[0]["cards"]] == [
        [["s1b1"], ["s1b2"]], [["s1b3"], ["s1b4"]], [["s1b5"], ["s1b6"]]]
    assert _ids(plan[-1]) == ["s1b7"]


def test_hidden_corner_logo_between_two_complete_panels_does_not_widen_the_middle_card(monkeypatch):
    pieces, blocks = _portfolio()
    pieces.extend([_txt("p1-t6", (440, 25, 600, 40), "Platforms"),
                   _pic("p1-i4", (880, 8, 956, 83), "images/corner.png")])
    on = {p.id: p for p in pieces}
    units = {}
    for label, panel in [(blocks[2], blocks[3]), (blocks[4], blocks[5])]:
        label["taken_into"] = panel["id"]
        units[panel["id"]] = {"own": [on[label["ids"][0]], on[panel["ids"][0]]]}
    blocks.insert(4, _img("logo", [pieces[-1]]))
    blocks.insert(0, _head("platforms", "p1-t6", "Platforms"))
    monkeypatch.setattr(site_v2, "running_pictures", lambda doc: {"images/corner.png"})
    site_v2.card_groups(_doc(blocks), {1: pieces}, units)
    leads = [b for b in blocks if b.get("_card")]
    assert [b["id"] for b in leads] == ["s1b1", "s1b4", "s1b6"]
    assert len({b["_card"]["row"] for b in leads}) == 1
    assert leads[1]["_card"]["w"] == 260


def test_markdown_preserves_only_a_heading_shown_in_its_independent_panel(monkeypatch):
    import pymupdf

    with pymupdf.open() as pdf:
        pdf.new_page(width=W, height=H)
        pdf_bytes = pdf.tobytes()

    for cut_state, caption, wanted in [("shown", "", 1), ("absent", "", 0), ("no_cut", "", 1),
                                        ("shown", "AGRI   BUSINESS", 0)]:
        pieces, blocks = _portfolio()
        doc = _doc(blocks)
        heading, panel = blocks[4:6]
        heading["taken_into"] = panel["id"]
        panel["caption"] = [{"t": caption}] if caption else []
        by_id = {p.id: p for p in pieces}
        own = [by_id[heading["ids"][0]], by_id[panel["ids"][0]]]
        units = {panel["id"]: {"own": own, "others": [], "pieces": pieces, "page": 1}}
        site_v2.card_groups(doc, {1: pieces}, units)
        doc = site_v2.normalise(doc)
        visible = {p.id for p in own}
        if cut_state == "absent":
            visible.remove(heading["ids"][0])
        cut = cutouts.Cut("svg", svg="<svg></svg>", width=260, height=200,
                          clip=(660, 100, 920, 300), shown=visible)
        monkeypatch.setattr(cutouts, "cut", lambda *args, **kwargs: None if cut_state == "no_cut" else cut)
        site_v2.make_cuts(doc, units, pdf_bytes, text_as_path=True)
        site_v2.release_taken(doc)
        md = site_v2.render_markdown_v2({**doc, "metadata": {"company": "C", "title": "T"}}, "/r/")
        assert md.count("### Agri Business\n") == wanted
        if cut_state == "shown" and not caption:
            assert md.index("### Paperboards") < md.index("### Agri Business") < md.index("images/p1-i3.png")


def test_picture_visibility_uses_the_peak_rgb_difference_and_exact_area(monkeypatch):
    import io

    import pymupdf
    from PIL import Image

    monkeypatch.setattr(site_v2, "_RGB_HISTOGRAM_BATCH_PIXELS", 13)
    # At 72 DPI each of the 20 by 20 source pixels occupies one PDF point. Twenty changed
    # pixels are exactly 5% of the visible area. The cutoff is strictly over 24 in any channel.
    cases = [
        ((255, 255, 255), (230, 255, 255), 20, True),
        ((255, 255, 255), (255, 231, 255), 20, False),
        ((0, 0, 0), (0, 0, 25), 19, False),
        ((0, 0, 0), (0, 25, 0), 20, True),
    ]
    for background, ink, changed, expected in cases:
        image = Image.new("RGB", (20, 20), background)
        image.putdata([ink] * changed + [background] * (400 - changed))
        encoded = io.BytesIO()
        image.save(encoded, format="PNG")
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=40, height=40)
            page.draw_rect(page.rect, color=None, fill=tuple(value / 255 for value in background))
            box = pymupdf.Rect(10, 10, 30, 30)
            xref = page.insert_image(box, stream=encoded.getvalue())
            source = pdf.tobytes()
        placement = _pic("p1-i1", tuple(box))
        placement.data["xref"] = xref
        assert site_v2.picture_seen(source, 1, placement) is expected



def test_rgb_change_histogram_agrees_across_unchanged_and_partial_batches(monkeypatch):
    import random

    generator = random.Random(93)
    before = generator.randbytes(3 * 43)
    after = bytearray(before)
    for offset in range(3 * 7, len(after)):
        after[offset] = generator.randrange(256)
    expected = [0] * 256
    for pixel in range(0, len(before), 3):
        difference = max(abs(before[i] - after[i]) for i in range(pixel, pixel + 3))
        expected[difference] += 1
    for limit in (7, 65_536):
        monkeypatch.setattr(site_v2, "_RGB_HISTOGRAM_BATCH_PIXELS", limit)
        assert site_v2._rgb_change_counts(before, bytes(after)) == expected
