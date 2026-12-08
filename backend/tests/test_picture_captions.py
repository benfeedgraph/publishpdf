"""Pictures with their own captions (award photos over their name bars): the slide's frame strips
never join them into one picture, a plain bar drawn as an image round a label is no picture, the
text set right under a picture is its caption, and the web page shows each picture over its
caption, row by row, as the PDF sets them."""
from app.render import ai_layout
from app.render.elements import Element, _captions_under, _keys_under, _label_bar, frame_strip


def _t(i, box, text, lines=1, **meta):
    return Element(i, "text", box, text=text, html=text, size=14.0, lines=lines, safe=True, meta=meta)


def test_frame_strips_along_the_edges_are_not_pictures():
    W, H = 960, 540
    assert frame_strip((0, 0, 20, 540), W, H) and frame_strip((940, 0, 960, 540), W, H)
    assert frame_strip((0, 0, 960, 18), W, H) and frame_strip((0, 526, 960, 540), W, H)
    # a photo along the left edge, a banner a third of the page high, a short strip: pictures
    assert not frame_strip((0, 0, 300, 540), W, H)
    assert not frame_strip((0, 0, 960, 180), W, H)
    assert not frame_strip((0, 200, 20, 300), W, H)


def test_a_plain_bar_round_its_label_is_no_picture():
    lines = [{"bbox": (55, 269, 174, 284), "spans": [{"text": "Inaugural UNDP-ICC", "chars": []}]},
             {"bbox": (90, 285, 140, 300), "spans": [{"text": "Award", "chars": []}]}]
    blocks = [{"bbox": (55, 269, 174, 300), "lines": lines}]
    photo = (40, 134, 208, 247)
    assert _label_bar((27, 259, 198, 313), blocks, photos=[photo])
    # the same box as a photo, a tall picture with a caption set on it, or a tile under no photo
    # (a box of its own under another box) stays a picture
    assert not _label_bar((27, 259, 198, 313), blocks, photos=[photo, (27, 259, 198, 313)])
    assert not _label_bar((27, 150, 198, 313), blocks, photos=[photo])
    assert not _label_bar((27, 259, 198, 313), blocks, photos=[])


def test_a_taller_picture_under_a_banner_is_no_key_of_it():
    banner, trophy, key = (0, 0, 960, 99), (325, 103, 386, 254), (325, 102, 500, 180)
    assert trophy in _keys_under([banner, trophy], set())
    assert len(_keys_under([banner, key], set())) == 1


def test_each_picture_takes_the_text_set_right_under_it_as_its_caption():
    pics = [(40, 134, 208, 247), (325, 103, 386, 254), (512, 120, 617, 249)]
    texts = [_t("t1", (55, 269, 174, 300), "Inaugural UNDP-ICC Award", lines=2),
             _t("t2", (230, 267, 458, 298), "World Business & Development Award", lines=2),
             _t("t3", (507, 271, 656, 285), "Sustainability Leadership", bg_box=(481, 264, 679, 306)),
             _t("t4", (540, 288, 624, 302), "Award, Zurich", bg_box=(481, 264, 679, 306)),
             _t("t5", (40, 420, 900, 470), "A long passage further down the page, no caption.", lines=3)]
    caps = _captions_under(pics, texts, fills=[], skip=set())
    assert {k: [c.text for c in v] for k, v in caps.items()} == {
        0: ["Inaugural UNDP-ICC Award"], 1: ["World Business & Development Award"],
        2: ["Sustainability Leadership", "Award, Zurich"]}


def test_a_caption_never_crosses_a_panel_edge():
    # the picture lies in a filled panel of pictures; the text under it lies outside that panel
    pics = [(100, 100, 200, 200), (210, 100, 300, 200)]
    texts = [_t("t1", (110, 210, 190, 224), "Outside the panel")]
    panel = ((90, 60, 310, 205), "#eeeeee")
    assert _captions_under(pics, texts, fills=[panel], skip=set()) == {}
    inside = ((90, 60, 310, 240), "#eeeeee")
    assert list(_captions_under(pics, texts, fills=[inside], skip=set())) == [0]


def test_a_caption_bar_or_a_backdrop_just_short_of_the_picture_parts_nothing():
    # a tall dark bar round the caption's three lines, and a backdrop ending 2pt short of the photo
    pics = [(222, 101, 401, 236), (36, 100, 215, 235)]
    texts = [_t("t1", (257, 245, 367, 276), "Afforestation Over 875,000 acres", lines=2)]
    fills = [((227, 234, 397, 302), "#1f3864"), ((0, 0, 399, 540), "#f2f2f2")]
    assert list(_captions_under(pics, texts, fills=fills, skip=set())) == [0]


def test_a_centred_caption_keeps_its_lines_whatever_their_size():
    pics = [(775, 103, 948, 238)]
    texts = [_t("t1", (787, 242, 936, 256), "Solid Waste Management"),
             _t("t2", (802, 258, 924, 284), "Well-being Out of Waste programme covers", lines=2),
             _t("t3", (818, 287, 905, 299), "15 million citizens")]
    texts[1].size = texts[2].size = 12.0
    caps = _captions_under(pics, texts, fills=[], skip=set())
    assert [c.text for c in caps[0]] == ["Solid Waste Management", "Well-being Out of Waste programme covers",
                                         "15 million citizens"]


def test_a_text_reaching_under_the_next_picture_is_no_caption():
    pics = [(40, 100, 200, 200), (240, 100, 400, 200)]
    texts = [_t("t1", (40, 210, 400, 224), "A line running under both pictures")]
    assert _captions_under(pics, texts, fills=[], skip=set()) == {}


def test_captioned_pictures_become_galleries_row_by_row_in_pdf_order():
    caps = {k: _t(f"p{k}c1", (0, 0, 1, 1), f"Award {k}") for k in range(1, 6)}
    boxes = {1: (40, 134, 208, 247), 2: (512, 120, 617, 249), 3: (325, 103, 386, 254),
             4: (360, 330, 522, 480), 5: (90, 316, 227, 481)}
    pics = {f"p{k}": Element(f"p{k}", "picture", b, meta={"caption": [caps[k]]}) for k, b in boxes.items()}
    by_id = {**pics, **{c.id: c for c in caps.values()}, "t1": _t("t1", (300, 40, 600, 60), "AWARDS")}
    secs = [{"type": "heading", "level": 1, "ids": ["t1"]},
            {"type": "gallery", "items": [{"picture": "p2", "caption": []}, {"picture": "p1", "caption": []}]},
            {"type": "picture", "picture": "p4", "caption": []},
            {"type": "picture", "picture": "p3", "caption": []},
            {"type": "picture", "picture": "p5", "caption": []}]
    out = ai_layout.caption_rows(secs, by_id)
    assert out[0]["type"] == "heading"                               # the heading stays on top
    rows = [[it["picture"] for it in s["items"]] for s in out[1:]]
    assert rows == [["p1", "p3", "p2"], ["p5", "p4"]]
    assert all(s["cols"] == len(s["items"]) for s in out[1:])
    assert out[1]["items"][0]["caption"] == ["p1c1"]


def test_galleries_never_join_pictures_across_another_section():
    caps = {k: _t(f"p{k}c1", (0, 0, 1, 1), f"Item {k}") for k in (1, 2)}
    pics = {f"p{k}": Element(f"p{k}", "picture", (100 * k, 100, 100 * k + 80, 180), meta={"caption": [caps[k]]})
            for k in (1, 2)}
    by_id = {**pics, **{c.id: c for c in caps.values()}, "t1": _t("t1", (0, 50, 300, 60), "Panel two")}
    secs = [{"type": "picture", "picture": "p1", "caption": []},
            {"type": "heading", "level": 2, "ids": ["t1"]},
            {"type": "picture", "picture": "p2", "caption": []}]
    out = ai_layout.caption_rows(secs, by_id)
    assert [s["type"] for s in out] == ["picture", "heading", "picture"]
    assert out[0]["caption"] == ["p1c1"] and out[2]["caption"] == ["p2c1"]


def test_the_caption_is_html_text_under_its_picture_once():
    cap = _t("p1c1", (40, 260, 200, 280), "Inaugural UNDP-ICC Award")
    pic = Element("p1", "picture", (40, 134, 208, 247), meta={"caption": [cap]})
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": []}], [pic],
                            crop_url=lambda e: "x.webp", W=960, H=540)
    assert html.count("Inaugural UNDP-ICC Award") == 1
    assert "<figcaption>Inaugural UNDP-ICC Award</figcaption>" in html


def test_a_title_a_list_item_or_a_value_under_a_picture_is_no_caption():
    pics = [(100, 100, 300, 200), (400, 100, 600, 200), (700, 100, 900, 200)]
    texts = [_t("t1", (120, 210, 280, 224), "Thank You"),
             _t("t2", (420, 210, 580, 224), "\u2022 Climate Resilience"),
             _t("t3", (720, 210, 880, 224), "\u25b2 3%")]
    texts[0].size = 30.0
    assert _captions_under(pics, texts, fills=[], skip=set(), largest=30.0) == {}


def test_a_gallery_shows_each_caption_as_one_line_of_text():
    caps = [_t("p1c1", (500, 270, 650, 285), "Sustainability Leadership", bg="#703f0c"),
            _t("p1c2", (540, 288, 624, 302), "Award, Zurich", bg="#703f0c")]
    p1 = Element("p1", "picture", (512, 120, 617, 249), meta={"caption": caps})
    p2 = Element("p2", "picture", (40, 134, 208, 247), meta={"caption": [_t("p2c1", (55, 269, 174, 300), "Inaugural")]})
    html = ai_layout.render([{"type": "gallery", "items": [{"picture": "p1", "caption": []}, {"picture": "p2", "caption": []}]}],
                            [p1, p2], crop_url=lambda e: "x.webp", W=960, H=540)
    assert "<figcaption>Sustainability Leadership Award, Zurich</figcaption>" in html
    assert html.index("Inaugural") < html.index("Sustainability")          # the PDF's order, left to right


def test_pictures_over_their_own_captions_are_never_joined_into_one_strip():
    from app.render.elements import _merge_rows
    turbine, hotel_a, hotel_b = (58, 108, 221, 261), (258, 114, 442, 267), (442, 114, 624, 267)
    # the turbine is over its own caption (block 0); the two hotel photos share one (block 1)
    out = _merge_rows([turbine, hotel_a, hotel_b], [False] * 3, [frozenset({0}), frozenset({1}), frozenset({1})])
    assert turbine in out and (258, 114, 624, 267) in out
    # with no captions the row is one strip, as before
    assert _merge_rows([turbine, hotel_a, hotel_b]) == [(58, 108, 624, 267)]


def test_a_caption_set_over_its_picture_is_shown_over_it():
    head = _t("t1", (40, 100, 200, 120), "Hygiene & Safety")
    pic = Element("p1", "picture", (40, 130, 200, 260))
    html = ai_layout.render([{"type": "picture", "picture": "p1", "caption": ["t1"]}], [pic, head],
                            crop_url=lambda e: "x.webp", W=960, H=540)
    assert html.index("Hygiene") < html.index("x.webp")



def test_a_caption_level_with_its_rows_captions_belongs_to_the_short_pack_over_it():
    # three packs in a row; the middle one is short, its name sits on the row's caption line
    pics = [(110, 325, 253, 411), (319, 317, 438, 442), (490, 320, 680, 430)]
    texts = [_t("t1", (113, 456, 259, 470), "Sunfeast Marie Light Vita"),
             _t("t2", (330, 450, 430, 464), "YiPPee! WoW Chicken"),
             _t("t3", (500, 450, 670, 464), "Bingo! Red Chilli")]
    caps = _captions_under(pics, texts, fills=[], skip=set())
    assert {k: [c.text for c in v] for k, v in caps.items()} == {
        0: ["Sunfeast Marie Light Vita"], 1: ["YiPPee! WoW Chicken"], 2: ["Bingo! Red Chilli"]}


def test_packs_of_one_product_set_overlapping_join_under_their_caption():
    from app.render.elements import _merge_rows
    packs = [(82, 138, 135, 229), (121, 118, 174, 209), (160, 146, 202, 232)]
    one = frozenset({8})
    assert _merge_rows(packs, [False] * 3, [one, one, one]) == [(82, 118, 202, 232)]


def test_a_panel_title_bar_between_two_panels_heads_the_one_under_it():
    # two panels, each a title bar over its photo; the second bar sits right under the first photo
    pics = [(10, 40, 400, 200), (10, 236, 400, 400)]
    texts = [_t("t1", (20, 10, 390, 30), "Leading FMCG Marketer", bg="#1f3864"),
             _t("t2", (20, 206, 390, 226), "Foremost Agri Player", bg="#1f3864")]
    assert _captions_under(pics, texts, fills=[], skip=set()) == {}


def test_a_photo_clipped_to_its_frame_is_the_part_inside_the_frame():
    # a campaign photo placed larger than its slot and clipped to it, its placement running under
    # a caption: its box is the slot, so it never swallows the caption or runs under its neighbours
    import pymupdf

    from app.render.elements import visible_boxes

    def page_with(caption: bool):
        doc = pymupdf.open()
        page = doc.new_page(width=400, height=300)
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
        pix.clear_with(200)
        page.insert_image(pymupdf.Rect(50, 50, 250, 200), pixmap=pix)
        page.clean_contents()
        xref = page.get_contents()[0]
        # the slot: x 100..200, y 80..150 on the page (PDF space counts y from the bottom)
        doc.update_stream(xref, b"q 100 150 100 70 re W n\n" + doc.xref_stream(xref) + b"\nQ\n")
        if caption:
            doc[0].insert_text((105, 170), "Its caption", fontsize=10)
        return doc, doc[0]
    doc, page = page_with(True)
    assert [tuple(round(v) for v in b) for b in visible_boxes(page, page.get_image_info())] == [(100, 80, 200, 150)]
    # a clip that hides no word (a pack cut to its outline) leaves the placement as it is
    doc2, page2 = page_with(False)
    assert [tuple(round(v) for v in b) for b in visible_boxes(page2, page2.get_image_info())] == [(50, 50, 250, 200)]


def test_pictures_in_different_drawn_frames_never_join_into_one_strip():
    from app.render.elements import _collages, _merge_rows
    # two photos side by side, each inside its own panel's border
    a, b = (265, 299, 468, 466), (518, 300, 700, 473)
    frames = [(254, 96, 478, 516), (493, 96, 725, 516)]
    assert _merge_rows([a, b], [False, False], [frozenset(), frozenset()], frames) == [a, b]
    # a photo whose reflection runs on below its panel's border is still in that panel
    a2, b2 = (265, 299, 468, 540), (518, 300, 700, 540)
    assert _merge_rows([a2, b2], [False, False], [frozenset(), frozenset()], [(254, 96, 478, 489), (493, 96, 725, 489)]) == [a2, b2]
    # in one panel (or with no border drawn) they join
    assert _merge_rows([a, b], [False, False], [frozenset(), frozenset()], [(250, 90, 730, 520)]) == [(265, 299, 700, 473)]
    # a collage never spans two panels either
    tiles = [(20, 150, 120, 250), (121, 150, 220, 250), (240, 150, 340, 250), (341, 150, 440, 250)]
    two = [(10, 100, 230, 300), (232, 100, 450, 300)]
    assert len(_collages(tiles, [], set(), two)) == 4
    assert len(_collages(tiles, [], set(), [])) == 1


def test_one_line_under_a_collage_is_its_caption_two_under_its_photos_make_a_gallery():
    from app.render.elements import _collages
    tiles = [(40, 150, 200, 250), (201, 150, 360, 250), (40, 251, 200, 350), (201, 251, 360, 350)]
    # one caption, a line and a half under the region: the collage's own caption
    one = [(150, 368, 250, 380)]
    assert len(_collages(tiles, one, set())) == 1
    # a caption that far under each of two photos: each photo is an item of a gallery
    two = [(70, 368, 170, 380), (230, 368, 330, 380)]
    assert len(_collages(tiles, two, set())) == 4


def test_a_strip_grazing_a_heading_bar_joins_but_one_cutting_a_logo_does_not():
    from app.render.elements import _merge_rows
    bar = (175, 82, 351, 127)          # a heading bar drawn as an image, with words on it
    packs = [(82, 118, 174, 229), (175, 146, 202, 232)]
    none = [frozenset()] * 3
    # the packs' strip reaches a few points into the bar's foot: it grazes the bar, cuts nothing
    assert (82, 118, 202, 232) in [tuple(b) for b in _merge_rows(packs + [bar], [False] * 3, none, None, {bar})]
    # into a picture with no words on it (a logo of a logo wall) the same strip cuts: no join
    assert (82, 118, 202, 232) not in [tuple(b) for b in _merge_rows(packs + [bar], [False] * 3, none, None, set())]



def test_boxes_of_one_set_are_alike():
    from app.render.elements import _alike
    # a column of four framed cards drawn from one template, a few points apart
    cards = [(569, 86, 950, 169), (569, 177, 948, 266), (569, 274, 948, 362), (568, 368, 947, 453)]
    assert all(_alike(a, b) for a in cards for b in cards if a != b)
    # a row of the same cards is a set too
    assert _alike((20, 100, 200, 300), (220, 102, 400, 298))
    # a box of another size, one set elsewhere (neither in its column nor its row), or the same
    # box over itself is no card of the set
    assert not _alike(cards[0], (569, 177, 948, 300))
    assert not _alike(cards[0], (300, 300, 681, 383))
    assert not _alike(cards[0], (570, 90, 951, 172))

def test_named_photos_of_a_grid_are_never_slices_or_one_strip():
    from app.render.elements import _merge_rows, _slices
    # a column of three framed photos, each just overlapping the next, each with its name set on it
    col = [(6, 75, 310, 223), (6, 219, 311, 372), (6, 369, 310, 521)]
    assert sorted(_slices(col, set(col))) == sorted(col)
    # one image cut into a top and a bottom half (no photo named on each, or halves meeting at the
    # seam) is one picture
    assert _slices(col[:2]) == [(6, 75, 311, 372)]
    assert _slices(col[:2], {col[0]}) == [(6, 75, 311, 372)]
    cut = [(294, 420, 945, 478), (294, 477, 945, 535)]
    assert _slices(cut, set(cut)) == [(294, 420, 945, 535)]
    # a row of photos, each with its name on it, stays a row of photos: no strip
    row = [(6, 75, 310, 223), (313, 77, 630, 223), (633, 77, 949, 222)]
    none = [frozenset()] * 3
    assert sorted(_merge_rows(row, [False] * 3, none, None, set(row), set(row))) == sorted(row)
    # the same row with no names on its pictures (packs; or a badge beside its labelled bar, words
    # on each but no photos), or a name on one of them only, is one strip
    assert _merge_rows(row, [False] * 3, none, None, set(row), set()) == [(6, 75, 949, 223)]
    assert _merge_rows(row, [False] * 3, none, None, set(), {row[0]}) == [(6, 75, 949, 223)]


def test_a_name_set_beside_its_product_is_its_caption_not_the_one_above():
    from app.render.elements import _captions_beside
    # a grid of products, each named on its right: the bottle's name beside it, and the box's
    # name beside the box (that name also lies centred right under the bottle above it)
    bottle, box = (558, 252, 604, 361), (400, 373, 541, 431)
    texts = [_t("t1", (607, 289, 683, 317), "Savlon Acne Bodywash", lines=2),
             _t("t2", (545, 378, 637, 392), "Sunfeast Baked"),
             _t("t3", (543, 395, 637, 438), "Creations French Style Butter Cookies", lines=3)]
    got = _captions_beside([bottle, box], texts, fills=[], skip=set())
    assert {k: [c.text for c in v] for k, v in got.items()} == {
        0: ["Savlon Acne Bodywash"], 1: ["Sunfeast Baked", "Creations French Style Butter Cookies"]}
    # read alone, the under rule would give the box's name to the bottle
    assert _captions_under([bottle, box], texts[1:], fills=[], skip=set())[0][0].text == "Sunfeast Baked"


def test_a_passage_or_a_far_or_off_centre_text_beside_a_picture_is_no_caption():
    from app.render.elements import _captions_beside
    pic = (100, 100, 300, 260)
    passage = _t("t1", (305, 120, 600, 240), " ".join(["word"] * 40), lines=3)
    far = _t("t2", (360, 170, 460, 184), "Too far away")
    high = _t("t3", (305, 96, 400, 110), "Level with its top only")
    assert _captions_beside([pic], [passage], fills=[], skip=set()) == {}
    assert _captions_beside([pic], [far], fills=[], skip=set()) == {}
    assert _captions_beside([pic], [high], fills=[], skip=set()) == {}
    # nor across another picture between them, nor for a chart (skip)
    near = _t("t4", (305, 170, 400, 184), "Its name")
    assert list(_captions_beside([pic], [near], fills=[], skip=set())) == [0]
    assert _captions_beside([pic], [near], fills=[], skip={0}) == {}


def test_a_cards_text_set_over_its_picture_is_read_before_it():
    head = _t("t1", (40, 100, 200, 120), "Healthier & Safer India")
    pic = Element("p1", "picture", (40, 130, 200, 260))
    note = _t("t2", (40, 270, 200, 284), "A line under the picture")
    card = {"title": [], "body": ["t1", "t2"], "picture": "p1",
            "flow": [{"type": "paragraph", "ids": ["t1"]}, {"type": "paragraph", "ids": ["t2"]}]}
    html = ai_layout.render([{"type": "cards", "cards": [card]}], [pic, head, note],
                            crop_url=lambda e: "x.webp", W=960, H=540)
    assert html.index("Healthier") < html.index("x.webp") < html.index("A line under")
    # a card whose text all lies under its picture keeps the picture first
    card2 = {"title": [], "body": ["t2"], "picture": "p1", "flow": [{"type": "paragraph", "ids": ["t2"]}]}
    html2 = ai_layout.render([{"type": "cards", "cards": [card2]}], [pic, note], crop_url=lambda e: "x.webp", W=960, H=540)
    assert html2.index("x.webp") < html2.index("A line under")


def test_a_gallery_never_runs_across_drawn_panels():
    # two panels side by side, two captioned products in each, all four on one row of the PDF
    left, right = (10, 80, 310, 500), (330, 80, 630, 500)
    caps = {k: _t(f"p{k}c1", (0, 0, 1, 1), f"Product {k}") for k in range(1, 5)}
    boxes = {1: (20, 100, 140, 200), 2: (160, 100, 300, 200), 3: (340, 100, 470, 200), 4: (490, 100, 620, 200)}
    pics = {f"p{k}": Element(f"p{k}", "picture", b, meta={"caption": [caps[k]], "panel_frame": left if k < 3 else right})
            for k, b in boxes.items()}
    by_id = {**pics, **{c.id: c for c in caps.values()}}
    secs = [{"type": "gallery", "items": [{"picture": f"p{k}", "caption": []} for k in (1, 3, 2, 4)]}]
    out = ai_layout.caption_rows(secs, by_id)
    assert [s["type"] for s in out] == ["cards"]
    rows = [[[it["picture"] for it in f["items"]] for f in c["flow"]] for c in out[0]["cards"]]
    assert rows == [[["p1", "p2"]], [["p3", "p4"]]]
    html = ai_layout.render(secs, list(pics.values()), crop_url=lambda e: f"{e.id}.webp", W=960, H=540)
    assert html.count("Product 1") == 1 and html.index("Product 2") < html.index("p3.webp")
    # with no panels drawn the row stays one gallery
    for p in pics.values():
        p.meta.pop("panel_frame")
    out2 = ai_layout.caption_rows(secs, by_id)
    assert [[it["picture"] for it in s["items"]] for s in out2] == [["p1", "p2", "p3", "p4"]]


def test_panels_side_by_side_are_cut_apart_under_a_line_set_across_them():
    from app.render import web_layout
    left, right = (330, 94, 633, 534), (643, 94, 955, 534)
    tag = _t("t1", (515, 29, 763, 53), "Strong Growth Platforms")        # over both panels
    h1 = _t("t2", (354, 96, 609, 110), "Adjacencies", panel_frame=left)
    h2 = _t("t3", (733, 90, 862, 104), "New Core")                       # on its panel's border: in no panel
    a = [Element(f"a{k}", "picture", (366, 130 + 90 * k, 624, 200 + 90 * k), meta={"panel_frame": left}) for k in range(3)]
    b = [Element(f"b{k}", "picture", (648, 125 + 90 * k, 950, 205 + 90 * k), meta={"panel_frame": right}) for k in range(3)]
    tree = web_layout.xy_cut([tag, h1, h2, *a, *b])
    assert "rows" in tree and [e.id for e in tree["rows"][0]["leaf"]] == ["t1"]
    cols = tree["rows"][1]["cols"]
    flat = [sorted(e.id for e in web_layout._flat(c)) for c in cols]
    assert flat == [["a0", "a1", "a2", "t2"], ["b0", "b1", "b2", "t3"]]
    # with no panels drawn the line over both keeps them in one column, as before
    for e in [h1, *a, *b]:
        e.meta.pop("panel_frame")
    assert "cols" not in web_layout.xy_cut([tag, h1, h2, *a, *b])


def test_a_group_of_pictures_keeps_the_title_over_its_top_picture():
    from app.render.web_layout import _Builder
    head = _t("p1t", (340, 100, 600, 150), "Regional tastes & Preferences", lines=2)
    top = Element("p1", "picture", (337, 166, 624, 386), meta={"title": head})
    low = Element("p2", "picture", (336, 387, 625, 540))
    b = _Builder([top, low])
    gid = b.group([top, low])
    g = next(e for e in b.extra if e.id == gid)
    assert g.meta["title"] is head
    # a title over a lower picture of the group is no title of the whole group
    b2 = _Builder([top, low])
    low.meta["title"], top.meta = head, {}
    gid2 = b2.group([top, low])
    g2 = next(e for e in b2.extra if e.id == gid2)
    assert "title" not in g2.meta


def test_an_icon_beside_its_line_is_no_product_with_a_caption():
    from app.render.elements import _captions_beside
    icon = (572, 367, 616, 407)                     # an icon of a list, about two lines high
    line = _t("t1", (628, 374, 815, 388), "Capital Markets & Forex Volatility")
    assert _captions_beside([icon], [line], fills=[], skip=set()) == {}


def test_a_logo_standing_on_its_caption_box_stays_in_that_boxs_card():
    ir, ir_box = Element("p2", "picture", (73, 110, 157, 164)), \
        Element("p3", "picture", (18, 165, 216, 241), meta={"labels": [_t("l1", (30, 180, 200, 200), "Integrated Report")]})
    gri, gri_box = Element("p4", "picture", (80, 300, 149, 359)), \
        Element("p5", "picture", (22, 360, 224, 509), meta={"labels": [_t("l2", (30, 380, 200, 400), "GRI based report")]})
    card = {"title": [], "body": [], "picture": "p2",
            "flow": [{"type": "picture", "picture": i, "caption": []} for i in ("p3", "p4", "p5")]}
    html = ai_layout.render([{"type": "cards", "cards": [card]}], [ir, ir_box, gri, gri_box],
                            crop_url=lambda e: f"{e.id}.webp", W=960, H=540)
    cards = html.split('<div class="ai-card">')[1:]
    assert len(cards) == 2 and "p4.webp" in cards[1] and "p5.webp" in cards[1] and "p4.webp" not in cards[0]


def test_every_picture_in_a_box_of_a_row_of_boxes_stays_in_its_card():
    from app.render.web_layout import panel_cards
    a, b = (700, 100, 860, 500), (20, 100, 680, 500)
    els = [_t("t1", (710, 110, 850, 130), "Recent Global Recognitions", panel_box=a),
           Element("p2", "picture", (720, 140, 840, 180), meta={}), _t("t2", (720, 185, 840, 200), "Rated AA", panel_box=a),
           Element("p1", "picture", (720, 260, 840, 300), meta={}), _t("t3", (720, 305, 840, 320), "Listed on DJSI", panel_box=a),
           _t("t4", (30, 110, 300, 130), "Action on Climate Change", panel_box=b), _t("t5", (30, 140, 300, 160), "41.2% renewables", panel_box=b)]
    for e in els:
        if e.kind == "text":
            e.bold = e.text[0].isupper() and len(e.text.split()) > 2
    out = panel_cards([{"type": "paragraph", "ids": [e.id for e in els]}], els)
    ids = [i for s in out if s["type"] == "cards" for c in s["cards"] for i in [c["picture"]] + c["body"] if i]
    assert "p1" in ids and "p2" in ids and sum(1 for s in out if s["type"] == "cards") == 1


def test_a_tile_of_photos_is_no_box_of_a_drawing_its_names_stay_apart():
    from app.render.elements import _node_boxes
    tile = ((0, 0, 399, 540), "#00153e")
    texts = [((91, 265, 199, 281), "ITC Master Chef"), ((95, 284, 191, 300), "Frozen Prawns"),
             ((81, 472, 201, 508), "ITC Farmland\nFrozen Vegetables")]
    assert _node_boxes([tile], texts, 960) == [(0.0, 0.0, 399.0, 540.0)]
    photos = [(20, 98, 277, 253), (38, 349, 243, 464)]
    assert _node_boxes([tile], texts, 960, photos) == []


def test_two_images_of_one_product_share_the_caption_centred_on_both():
    from app.render.elements import _shared_captions
    spice, pepper, other = (654, 138, 844, 255), (845, 122, 945, 263), (346, 101, 557, 243)
    blocks = [{"bbox": (759, 264, 864, 300)}, {"bbox": (348, 264, 575, 299)}]
    caps = [frozenset({0}), frozenset(), frozenset({1})]
    assert _shared_captions([spice, pepper, other], caps, blocks)[1] == frozenset({0})
    # a caption centred on its own picture alone is not shared with the picture beside it
    blocks2 = [{"bbox": (690, 264, 810, 300)}, {"bbox": (348, 264, 575, 299)}]
    assert _shared_captions([spice, pepper, other], caps, blocks2)[1] == frozenset()


def test_photos_under_one_title_are_one_collage_the_next_groups_heading_no_caption():
    from app.render.elements import _collages
    shots = [(17, 115, 227, 239), (228, 136, 250, 180), (251, 123, 322, 180), (5, 188, 126, 236), (248, 187, 316, 234)]
    title, nxt = (100, 103, 265, 119), (137, 239, 228, 255)                  # "Branded Packaged Foods", "Personal Care"
    next_shots = [(97, 268, 225, 334)]
    out = _collages(shots + next_shots, [title, nxt], set(), None, {shots[0], next_shots[0]})
    assert (5, 115, 322, 239) in out and next_shots[0] in out
    # without the next group under it, the line right under a shot is the region's caption: no collage
    assert len(_collages(shots, [title, nxt], set(), None, {shots[0]})) == len(shots)


def test_a_title_bar_standing_on_the_picture_under_it_is_no_caption_of_the_one_above():
    upper, lower = (25, 256, 365, 334), (117, 405, 294, 518)
    texts = [_t("t1", (137, 351, 278, 367), "Foremost Agri Player"), _t("t2", (157, 370, 257, 384), "Pioneering Rural"),
             _t("t3", (161, 387, 250, 401), "Transformation")]
    texts[1].size = texts[2].size = 14.0
    assert 0 not in _captions_under([upper, lower], texts, fills=[], skip=set())
    # an award's caption under its trophy, the next row's trophy a line further down, stays its caption
    trophy, next_row = (40, 134, 208, 247), (90, 316, 227, 481)
    award = [_t("t1", (55, 269, 174, 300), "Inaugural UNDP-ICC Award", lines=2)]
    assert list(_captions_under([trophy, next_row], award, fills=[], skip=set())) == [0]


def test_a_card_keeps_two_labelled_photo_groups_side_by_side_under_one_banner():
    from app.render import web_layout
    banner = _t("t1", (254, 77, 414, 93), "Leading FMCG Marketer")
    foods_t = _t("t2", (100, 96, 265, 110), "Branded Packaged Foods")
    foods = Element("p1", "picture", (5, 115, 380, 239))
    pc_t = _t("t3", (137, 242, 228, 256), "Personal Care")
    pc = Element("p2", "picture", (25, 262, 365, 334))
    es_t = _t("t4", (431, 96, 584, 110), "Education & Stationery")
    es = Element("p3", "picture", (401, 133, 621, 219))
    sm_t = _t("t5", (402, 236, 613, 252), "Safety Matches")
    sm = Element("p4", "picture", (434, 262, 586, 338))
    right = [_t("t6", (672, 83, 887, 118), "Paperboards"), Element("p5", "picture", (648, 132, 909, 338))]
    els = [banner, foods_t, foods, pc_t, pc, es_t, es, sm_t, sm, *right]
    secs, drawn = web_layout.auto_layout(els)
    card = next(c for s in secs if s["type"] == "cards" for c in s["cards"] if "p1" in web_layout._section_ids({"type": "cards", "cards": [c]}))
    inner = [f for f in card["flow"] if f["type"] == "cards"]
    assert inner, card
    ids = [web_layout._section_ids({"type": "cards", "cards": [c]}) for c in inner[0]["cards"]]
    assert any("p1" in x and "p2" in x and "p3" not in x for x in ids) and any("p3" in x and "p4" in x for x in ids)


def test_a_line_of_a_list_or_between_two_pictures_is_no_name_beside_a_product():
    from app.render.elements import _captions_beside
    photo = (0, 200, 118, 330)
    entry = _t("t1", (125, 255, 205, 270), "68-135 Environmental Stewardship")
    above = _t("t2", (125, 225, 205, 240), "62-67 Creating Sustained Economic Value")
    assert list(_captions_beside([photo], [entry], fills=[], skip=set())) == [0]
    assert _captions_beside([photo], [entry, above], fills=[], skip=set()) == {}
    # words set between the two halves of a wreath belong to the wreath
    left, right = (40, 80, 70, 160), (150, 80, 180, 160)
    award = _t("t3", (72, 110, 148, 124), "Best Luxury Hotel Chain")
    assert _captions_beside([left, right], [award], fills=[], skip=set()) == {}


def test_pictures_under_different_title_bars_are_never_one_strip():
    from app.render.elements import _merge_rows
    infotech, hotel_a, hotel_b = (315, 405, 509, 519), (530, 406, 693, 518), (696, 406, 858, 517)
    none = [frozenset()] * 3
    hotels_bar = (530, 346, 857, 404)
    out = _merge_rows([infotech, hotel_a, hotel_b], [True, False, False], none, None, None, heads=[hotels_bar])
    assert infotech in out and (530, 406, 858, 518) in out
    # without the bars: the photo under its own title still never joins the photos beside it,
    # which join each other (a titled picture never joins one clear of it: _merge_rows)
    assert _merge_rows([infotech, hotel_a, hotel_b], [True, False, False], none) == [infotech, (530, 406, 858, 518)]


def test_a_picture_running_into_the_footer_bar_is_cut_at_the_bar():
    from app.render.elements import _off_furniture
    bar = (800, 521, 960, 540)
    assert _off_furniture((658, 165, 938, 540), [bar], 540) == (658, 165, 938, 521)
    # a picture beside the bar, or one the cut would mostly remove, keeps its box
    assert _off_furniture((25, 164, 320, 540), [bar], 540) == (25, 164, 320, 540)
    assert _off_furniture((820, 500, 900, 540), [bar], 540) == (820, 500, 900, 540)


def test_a_tiles_label_beside_the_cards_picture_is_not_read_before_it():
    # the next tile's label sits level with this picture's top, beside it: it stays after the picture
    pic = Element("p4", "picture", (179, 262, 305, 340))
    nxt = _t("t1", (310, 247, 436, 259), "Supply Chain")
    nxt_pic = Element("p6", "picture", (310, 262, 436, 340))
    card = {"title": [], "body": ["t1", "p6"], "picture": "p4",
            "flow": [{"type": "heading", "level": 3, "ids": ["t1"]}, {"type": "picture", "picture": "p6", "caption": []}]}
    html = ai_layout.render([{"type": "cards", "cards": [card]}], [pic, nxt, nxt_pic],
                            crop_url=lambda e: f"{e.id}.webp", W=960, H=540)
    assert html.index("p4.webp") < html.index("Supply Chain") < html.index("p6.webp")


def test_a_word_beside_a_photo_tile_is_no_name_of_it():
    from app.render.elements import _captions_beside
    tile = (637, 131, 994, 337)                     # a photo tile, more than twelve lines high
    badge = _t("t1", (1002, 209, 1036, 218), "On Track")
    assert _captions_beside([tile], [badge], fills=[], skip=set()) == {}
    pack = (558, 252, 604, 361)
    label = _t("t2", (607, 289, 683, 303), "Savlon", bg="#2b5f9e")
    assert _captions_beside([pack], [label], fills=[], skip=set()) == {}     # a word on a badge: a status


def test_a_logo_carrying_on_a_column_of_logos_into_the_margin_band_is_content_a_template_mark_is_not():
    # (AR narrative p6: one brand logo before each row of packs, the last one in the page's foot band)
    from app.render.elements import corner_mark, corner_marks, in_a_run
    W, H = 595.0, 842.0
    yippee, bingo, sunrise = (47, 511, 104, 550), (39, 610, 111, 652), (46, 720, 105, 754)
    packs = [(128, 721, 503, 763), (118, 601, 543, 647)]
    assert in_a_run(sunrise, [yippee, bingo, *packs])
    assert not corner_mark(sunrise, W, H, [yippee, bingo, sunrise, *packs])
    assert sunrise not in corner_marks([yippee, bingo, sunrise, *packs], W, H)
    # a template's mark stands alone: off the line of the logos under it (its middle far from
    # theirs), or set at another step than theirs, it is still the corner mark
    itc, msci, dow = (882, 0, 960, 85), (818, 172, 933, 213), (818, 299, 933, 341)
    assert corner_mark(itc, 960, 540, [itc, msci, dow])
    assert corner_mark(sunrise, W, H, [(46, 400, 105, 434), (46, 520, 105, 554), sunrise])   # gaps 86 / 166
    # a lone small picture in the corner, no run at all, is the mark as before
    assert corner_mark(sunrise, W, H, [sunrise, (128, 721, 503, 763)])


def test_an_icon_grids_icons_each_head_their_own_item_card():
    # (acquisition p6: six one-ink icons, each with its figure and words right of it)
    from app.render import elements, web_layout
    from app.render.elements import Element

    def pic(i, b):
        return Element(i, "picture", b)

    def tx(i, t, b, **m):
        return Element(i, "text", b, text=t, html=t, size=12.0, color="#002060", meta=dict(m))
    icons = {(105, 101, 172, 168), (547, 104, 614, 171), (98, 249, 178, 315), (553, 252, 607, 306)}
    els = [pic("p1", (105, 101, 172, 168)), tx("t1", "8,344 cr. FY24 Revenue", (183, 103, 300, 150)),
           pic("p2", (547, 104, 614, 171)), tx("t2", "21% EBITDA Margin", (624, 103, 740, 160)),
           pic("p3", (98, 249, 178, 315)), tx("t3", "Well-established player", (183, 258, 420, 300)),
           tx("t4", "Scale | Range", (183, 300, 330, 312)),
           pic("p4", (553, 252, 607, 306)), tx("t5", "In its own card", (620, 255, 800, 290), panel_box=(610, 240, 900, 320)),
           tx("t6", "*Note", (700, 500, 800, 510))]
    lone = elements._mark_icon_items(els, icons)
    by = {e.id: e for e in els}
    assert [e.id for e in lone] == ["p4"]                       # its words are a panel's: no free item
    assert by["p1"].meta["tile"][2] == "picture" and by["t1"].meta["tile"] == (by["p1"].meta["tile"][0], None, "title")
    assert by["t4"].meta["tile"] == (by["p3"].meta["tile"][0], None, "body")
    assert "tile" not in by["t5"].meta and "tile" not in by["t6"].meta
    secs = [{"type": "paragraph", "ids": ["t1", "t2", "t3", "t4"]}, {"type": "gallery", "items": [
        {"picture": "p1", "caption": []}, {"picture": "p2", "caption": []}, {"picture": "p3", "caption": []}]}]
    out = web_layout.tile_cards(secs, [e for e in els if e.id != "p4"])
    cards = out[0]["cards"]
    assert [(c["title"], c["picture"]) for c in cards] == [(["t1"], "p1"), (["t2"], "p2"), (["t3"], "p3")]
    assert cards[2]["body"] == ["t4"]
    # two tiles' pictures are never grouped into one picture
    assert web_layout._apart([by["p1"], by["p2"]])


def test_a_lone_figure_under_a_photo_is_no_axis():
    from app.render.elements import _axis_words
    assert _axis_words("Q2 FY22  Q2 FY25  Q2 FY27") and _axis_words("2026") and _axis_words("12.5 13.2")
    assert not _axis_words("29")                       # (AR p26: 'Openings 29' set large under a photo)
    assert not _axis_words("hotels in 24 months")


def test_a_name_centred_over_a_narrower_icon_heads_it_and_a_grid_of_titled_pictures_keeps_its_titles():
    from app.render.elements import Element, _titles_over

    def tx(i, t, b):
        return Element(i, "text", b, text=t, html=t, size=14.0, color="#002060")
    big = Element("t0", "text", (10, 10, 300, 40), text="Synergistic Growth", html="", size=24.0)
    icon, photo = (188, 130, 262, 204), (333, 126, 441, 217)
    wheel = (330, 279, 434, 363)
    gov = tx("t1", "Robust Governance, Systems & Processes", (160, 80, 299, 115))
    talent = tx("t2", "High quality Talent Pool", (340, 80, 430, 115))
    digital = tx("t3", "Digital capabilities", (352, 236, 428, 271))
    out = _titles_over([icon, photo, wheel], [big, gov, talent, digital])
    assert out[0] is gov and out[1] is talent        # centred over a narrower icon
    assert out[2] is digital                          # under a titled photo, over its own picture
    # alone (no grid of titled pictures), a line between two pictures is the upper one's caption
    assert 1 not in _titles_over([photo, wheel], [big, digital])
    # a label pill drawn as an image carries its own name: the slide's tagline centred over it
    # (Q1 p14 'Reinforcing market standing' over 'Portfolio Fortification') is no title of it
    pill = (597, 71, 839, 107)
    tagline = tx("t4", "Reinforcing market standing", (560, 30, 880, 52))
    assert 0 in _titles_over([pill], [big, tagline])
    assert 0 not in _titles_over([pill], [big, tagline], worded={0})
