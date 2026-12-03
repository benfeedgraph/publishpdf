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

